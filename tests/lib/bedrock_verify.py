"""Pure message-stream verification tests; never starts a model client."""

import copy
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

SOURCE = Path(__file__).resolve().parents[2] / "conf.d/bedrock-api-key/verify.py"
VERIFY = runpy.run_path(str(SOURCE))
REPORTED = "global.anthropic.claude-opus-9-9"
PROFILE = VERIFY["CLAUDE_MODELS"]["opus"]
NONCE = "synthetic-nonce"


class VerifyContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.fixture = (Path(temporary.name) / "fixture.txt").resolve()
        self.events: list[dict[str, Any]] = [
            {
                "type": "assistant",
                "message": {
                    "model": REPORTED,
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "call-1",
                            "name": "Read",
                            "input": {"file_path": str(self.fixture)},
                        }
                    ],
                },
            },
            {
                "type": "user",
                "message": {
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "call-1",
                            "content": NONCE,
                            "is_error": False,
                        }
                    ]
                },
            },
            {
                "type": "assistant",
                "message": {
                    "model": REPORTED,
                    "content": [{"type": "text", "text": NONCE}],
                },
            },
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": NONCE,
                "modelUsage": {REPORTED: {"contextWindow": 1000000}},
            },
        ]

    def verify(self, events, profile=PROFILE):
        raw = b"\n".join(json.dumps(event).encode() for event in events)
        return VERIFY["inspect_stream"](raw, self.fixture, NONCE, "Read", profile)

    def test_actual_round_trip_is_required(self):
        result = self.verify(self.events)
        self.assertTrue(result["tool_round_trip"])
        self.assertTrue(result["client_model_label_verified"])
        self.assertTrue(result["response_model_verified"])
        self.assertFalse(result["wire_model_id_verified"])
        self.assertEqual(result["reported_context_windows"], [1000000])

    def test_family_pattern_accepts_any_version_of_its_own_family_only(self):
        profile = VERIFY["CLAUDE_MODELS"]["sonnet"]
        for reported in (
            "global.anthropic.claude-sonnet-9-9",
            "anthropic.claude-sonnet-9-9",
            "claude-sonnet-9-9",
            "claude-sonnet-9-9[1m]",
            "global.anthropic.claude-sonnet-9-9-20990101-v1:0",
        ):
            events = copy.deepcopy(self.events)
            events[0]["message"]["model"] = reported
            events[2]["message"]["model"] = reported
            self.assertTrue(self.verify(events, profile)["response_model_verified"])
        events[0]["message"]["model"] = "claude-sonnet-9-9"
        events[2]["message"]["model"] = "claude-sonnet-9-8"
        self.assertEqual(
            self.verify(events, profile)["reported_models"],
            ["claude-sonnet-9-8", "claude-sonnet-9-9"],
        )
        for reported in (
            "global.anthropic.claude-opus-9-9",
            "claude-opus-9-9",
            "global.anthropic.claude-sonnet-",
            "global.anthropic.claude-sonnet-9-9 ",
            "global.anthropic.claude-sonnet-9-9/x",
            "global.anthropic.claude-sonnet-9-9:x",
            "global.anthropic.claude-sonnet-9-9-extra!",
            "eu.anthropic.claude-sonnet-9-9",
            "sonnet",
            "bedrock-sonnet",
        ):
            events = copy.deepcopy(self.events)
            events[0]["message"]["model"] = reported
            events[2]["message"]["model"] = reported
            self.assertRaisesRegex(
                ValueError, "response-model-mismatch", self.verify, events, profile
            )

    def test_unmatched_model_is_labelled_by_pattern_not_echoed(self):
        profile = VERIFY["CLAUDE_MODELS"]["haiku"]
        other = "global.anthropic.claude-opus-9-9"
        self.assertEqual(VERIFY["safe_model_label"](other), other)
        self.assertEqual(VERIFY["safe_model_label"](other + "/x"), "unrecognized")
        self.assertEqual(VERIFY["safe_model_label"](other + "a" * 99), "unrecognized")
        self.assertEqual(
            VERIFY["safe_model_label"]("global.other.opus-9"), "unrecognized"
        )
        events = copy.deepcopy(self.events)
        events[0]["message"]["model"] = other
        raw = b"\n".join(json.dumps(event).encode() for event in events)
        with self.assertRaises(VERIFY["VerificationError"]) as raised:
            VERIFY["inspect_stream"](
                raw, self.fixture, NONCE, "Read", profile, label="haiku"
            )
        report = VERIFY["failure_report"](raised.exception)
        self.assertEqual(report["reason"], "response-model-mismatch")
        self.assertEqual(
            report["diagnostics"]["model_identity"],
            {"expected": "haiku", "reported": other, "reported_type": "string"},
        )

    def test_relative_tool_paths_use_the_client_fixture_directory(self):
        for path in ("fixture.txt", "./fixture.txt", str(self.fixture)):
            events = copy.deepcopy(self.events)
            events[0]["message"]["content"][0]["input"]["file_path"] = path
            self.assertTrue(self.verify(events)["tool_round_trip"])
        events[0]["message"]["content"][0]["input"]["file_path"] = "../fixture.txt"
        self.assertRaises(ValueError, self.verify, events)

    def test_text_only_and_incomplete_calls_fail(self):
        for indexes in ((2, 3), (0, 2, 3), (0, 1, 3)):
            self.assertRaises(
                ValueError, self.verify, [self.events[i] for i in indexes]
            )

    def test_fallback_is_not_counted_as_requested_model(self):
        events = copy.deepcopy(self.events)
        events[2]["message"]["model"] = "claude-sonnet-9-9"
        self.assertRaises(ValueError, self.verify, events)

    def test_model_identity_diagnostics_preserve_strict_matching(self):
        canary = "SYNTHETIC_SECRET_NEVER_OUTPUT"
        for value, label, kind in (
            ("opus", "opus", "string"),
            ("unknown", "unknown", "string"),
            (canary, "unrecognized", "string"),
            (None, "unrecognized", "missing"),
            ({"private": canary}, "unrecognized", "non-string"),
            ([], "unrecognized", "non-string"),
        ):
            events = copy.deepcopy(self.events)
            events[0]["message"]["model"] = value
            with self.assertRaises(VERIFY["VerificationError"]) as raised:
                self.verify(events)
            report = VERIFY["failure_report"](raised.exception)
            self.assertEqual(report["reason"], "response-model-mismatch")
            self.assertEqual(
                report["diagnostics"]["model_identity"],
                {"expected": "unknown", "reported": label, "reported_type": kind},
            )
            self.assertNotIn(canary.lower(), json.dumps(report).lower())

    def test_model_identity_fields_are_rewhitelisted(self):
        canary = "SYNTHETIC_SECRET_NEVER_OUTPUT"
        report = VERIFY["safe_diagnostics"](
            {
                "model_identity": {
                    "expected": canary,
                    "reported": canary,
                    "reported_type": canary,
                    "extra": canary,
                }
            }
        )
        self.assertEqual(
            report["model_identity"],
            {
                "expected": "unrecognized",
                "reported": "unrecognized",
                "reported_type": "unrecognized",
            },
        )
        self.assertNotIn(canary, json.dumps(report))
        for invalid in (canary, [], 1):
            self.assertNotIn(
                "model_identity",
                VERIFY["safe_diagnostics"]({"model_identity": invalid}),
            )

    def test_nonobject_assistant_message_is_invalid_stream(self):
        events = copy.deepcopy(self.events)
        events[0]["message"] = "SYNTHETIC_PRIVATE_MESSAGE"
        self.assertRaisesRegex(
            VERIFY["VerificationError"], "invalid-stream", self.verify, events
        )

    def test_unexpected_file_or_tool_fails(self):
        events = copy.deepcopy(self.events)
        events[0]["message"]["content"][0]["input"]["file_path"] = "/tmp/other"
        self.assertRaises(ValueError, self.verify, events)
        events = copy.deepcopy(self.events)
        events[0]["message"]["content"][0]["input"] = {"path": str(self.fixture)}
        self.assertRaises(ValueError, self.verify, events)
        events = copy.deepcopy(self.events)
        events[0]["message"]["content"][0]["name"] = "Bash"
        self.assertRaises(ValueError, self.verify, events)

    def test_tool_error_and_wrong_nonce_fail(self):
        events = copy.deepcopy(self.events)
        events[1]["message"]["content"][0]["is_error"] = True
        self.assertRaises(ValueError, self.verify, events)
        events = copy.deepcopy(self.events)
        events[1]["message"]["content"][0]["content"] = "other"
        self.assertRaises(ValueError, self.verify, events)

    def test_duplicate_result_and_failed_result_fail(self):
        self.assertRaises(ValueError, self.verify, [*self.events, self.events[-1]])
        events = copy.deepcopy(self.events)
        events[-1]["is_error"] = True
        self.assertRaises(ValueError, self.verify, events)

    def test_result_must_be_text_and_other_actions_are_rejected(self):
        events = copy.deepcopy(self.events)
        events[-1]["result"] = {NONCE: True}
        self.assertRaises(ValueError, self.verify, events)
        for kind in ("server_tool_use", "web_search_tool_result", "unknown_action"):
            events = copy.deepcopy(self.events)
            events[0]["message"]["content"].append({"type": kind, "name": "web_search"})
            self.assertRaises(ValueError, self.verify, events)

    def test_single_model_selection_is_bounded_to_known_models(self):
        self.assertEqual(VERIFY["selected_models"]("sonnet"), ["sonnet"])
        self.assertEqual(
            VERIFY["selected_models"](None), ["fable", "opus", "sonnet", "haiku"]
        )
        for model in ("unknown", "bedrock-opus", "global.anthropic.claude-opus-9-9"):
            self.assertRaises(ValueError, VERIFY["selected_models"], model)

    def test_failure_summary_redacts_unknown_fields(self):
        canary = "SYNTHETIC_SECRET_NEVER_OUTPUT"
        report = VERIFY["failure_report"](ValueError(canary), model=canary)
        self.assertEqual(report["reason"], "unclassified")
        self.assertNotIn(canary.lower(), json.dumps(report).lower())
        report = VERIFY["failure_report"](
            VERIFY["VerificationError"]("response-model-mismatch"), model="opus"
        )
        self.assertEqual(report["reason"], "response-model-mismatch")
        self.assertEqual(report["phase"], "stream")
        self.assertEqual(report["model"], "opus")
        self.assertNotIn("client", report)
        error = VERIFY["VerificationError"](
            canary,
            phase=canary,
            diagnostics={
                "codes": [canary, {}, "access-denied"],
                "http_statuses": [canary, 401, {}, True],
                "parameters": [canary, {}, "model"],
                "stdout_received": canary,
            },
        )
        report = VERIFY["failure_report"](error)
        self.assertNotIn(canary.lower(), json.dumps(report).lower())
        self.assertEqual(report["diagnostics"]["codes"], ["access-denied"])
        self.assertEqual(report["diagnostics"]["http_statuses"], [401])
        self.assertEqual(report["diagnostics"]["parameters"], ["model"])
        self.assertFalse(report["diagnostics"]["stdout_received"])

    def test_preflight_failure_keeps_its_safe_reason(self):
        report = VERIFY["failure_report"](ValueError("runtime-required"))
        self.assertEqual(report["reason"], "runtime-required")
        self.assertEqual(report["phase"], "preflight")
        self.assertFalse(report["deployment_ready"])

    def test_client_diagnostics_emit_only_fixed_markers(self):
        observer = VERIFY["ClientDiagnostics"]()
        canary = b"SYNTHETIC_SECRET_NEVER_OUTPUT"
        observer.observe("stderr", canary + b" AccessDeniedExcep")
        observer.observe("stderr", b"tion: HTTP 403 " + canary)
        report = observer.report()
        self.assertIn("access-denied", report["codes"])
        self.assertIn(403, report["http_statuses"])
        self.assertNotIn(canary.decode(), json.dumps(report))

    def test_mcp_configuration_errors_remain_redacted_across_chunks(self):
        canary = b"SYNTHETIC_SECRET_NEVER_OUTPUT"
        raw = (
            b"\x1b[31mError: Invalid MCP configuration:\n"
            b"mcpServers: Invalid input " + canary + b"\x1b[39m"
        )
        for split in range(len(raw) + 1):
            observer = VERIFY["ClientDiagnostics"]()
            observer.observe("stderr", raw[:split])
            observer.observe("stderr", raw[split:])
            report = VERIFY["safe_diagnostics"](observer.report())
            self.assertIn("mcp-configuration", report["codes"])
            self.assertFalse(report["stdout_received"])
            self.assertTrue(report["stderr_received"])
            self.assertEqual(report["http_statuses"], [])
            self.assertNotIn(canary.decode().lower(), json.dumps(report).lower())
            self.assertLessEqual(len(observer.tails["stderr"]), 512)

    def test_claude_launcher_errors_have_fixed_redacted_categories(self):
        canary = b"SYNTHETIC_SECRET_NEVER_OUTPUT"
        for code, expected in (
            (b"bootstrap-failed", {"claude-launcher", "key-helper"}),
            (b"invalid-key", {"claude-launcher", "key-helper"}),
            (b"settings-format", {"claude-launcher"}),
        ):
            raw = b"claude-bedrock: " + code + b" (launcher): " + canary
            for split in range(len(raw) + 1):
                observer = VERIFY["ClientDiagnostics"]()
                observer.observe("stderr", raw[:split])
                observer.observe("stderr", raw[split:])
                report = VERIFY["safe_diagnostics"](observer.report())
                self.assertEqual(set(report["codes"]), expected)
                self.assertNotIn(canary.decode().lower(), json.dumps(report).lower())

    def test_request_errors_report_only_known_parameters(self):
        canary = "SYNTHETIC_SECRET_NEVER_OUTPUT"
        message = json.dumps(
            {
                "error": {
                    "type": "invalid_request_error",
                    "code": "unsupported_parameter",
                    "message": canary,
                    "param": "reasoning.effort",
                }
            }
        )
        for raw in (message.encode(), json.dumps({"result": message}).encode()):
            for split in range(len(raw) + 1):
                observer = VERIFY["ClientDiagnostics"]()
                observer.observe("stderr", raw[:split])
                observer.observe("stderr", raw[split:])
                report = observer.report()
                self.assertEqual(report["parameters"], ["reasoning.effort"])
                self.assertIn("request-validation", report["codes"])
                self.assertIn("unsupported", report["codes"])
                self.assertNotIn(canary.lower(), json.dumps(report).lower())
                self.assertLessEqual(len(observer.tails["stderr"]), 512)

    def test_parameter_prefix_is_bounded_across_chunks(self):
        raw = b"param" + b" " * 600 + b'"model"'
        for split in (0, 5, len(raw) - 7, len(raw)):
            observer = VERIFY["ClientDiagnostics"]()
            observer.observe("stderr", raw[:split])
            observer.observe("stderr", raw[split:])
            self.assertEqual(observer.report()["parameters"], [])
        observer = VERIFY["ClientDiagnostics"]()
        observer.observe("stderr", b"param" + b" " * 32768 + b"!")
        self.assertEqual(observer.report()["parameters"], [])
        self.assertLessEqual(len(observer.tails["stderr"]), 512)

    def test_maximum_parameter_padding_has_stable_chunk_results(self):
        raw = b"parameter" + b" " * 16 + b":" + b" " * 16
        raw += b'"tools[0].' + b"x" * 110 + b'"'
        for split in range(len(raw) + 1):
            observer = VERIFY["ClientDiagnostics"]()
            observer.observe("stdout", raw[:split])
            observer.observe("stdout", raw[split:])
            self.assertEqual(observer.report()["parameters"], ["tools"])

    def test_parameter_paths_are_closed_and_private_suffixes_are_hidden(self):
        observer = VERIFY["ClientDiagnostics"]()
        canary = "SYNTHETIC_SECRET_NEVER_OUTPUT"
        text = (
            "Unsupported field: 'parallel_tool_calls'. "
            '"param": "tools[0].parameters.properties.' + canary + '" '
            '"param": "' + canary + '" '
            '"param": "model-' + canary + '" '
            '"param": "' + "x" * 200 + '" '
        )
        observer.observe("stdout", text.encode())
        report = observer.report()
        self.assertEqual(report["parameters"], ["parallel_tool_calls", "tools"])
        self.assertNotIn(canary.lower(), json.dumps(report).lower())
        self.assertEqual(
            VERIFY["safe_diagnostics"]({"parameters": [canary, {}, "model", "model"]})[
                "parameters"
            ],
            ["model"],
        )

    def test_client_failure_preserves_reason_and_exit_code(self):
        class FailedProcess(ValueError):
            returncode = 2

        def fail_process(*_args, **kwargs):
            kwargs["observe"](
                "stderr",
                b'HTTP 400 {"type":"invalid_request_error","param":"service_tier"}',
            )
            raise FailedProcess("failed")

        control = {"capture": mock.Mock(side_effect=fail_process)}
        with (
            mock.patch.object(runpy, "run_path", return_value=control),
            self.assertRaises(VERIFY["VerificationError"]) as raised,
        ):
            VERIFY["capture"](
                ["synthetic-client"], {}, self.fixture.parent, "synthetic-control"
            )
        report = VERIFY["failure_report"](raised.exception, model="opus")
        self.assertEqual(report["phase"], "client")
        self.assertEqual(report["reason"], "client-failed")
        self.assertEqual(report["returncode"], 2)
        self.assertEqual(report["diagnostics"]["http_statuses"], [400])
        self.assertEqual(report["diagnostics"]["parameters"], ["service_tier"])
        self.assertIn("request-validation", report["diagnostics"]["codes"])

    def test_successful_capture_can_share_observations(self):
        observer = VERIFY["ClientDiagnostics"]()
        raw = b"synthetic-output"

        def captured(*_args, **kwargs):
            kwargs["observe"]("stdout", raw)
            kwargs["observe"]("stderr", b"synthetic-warning")
            return raw

        with mock.patch.object(runpy, "run_path", return_value={"capture": captured}):
            result = VERIFY["capture"](
                ["synthetic-client"],
                {},
                self.fixture.parent,
                "synthetic-control",
                diagnostics=observer,
            )
        self.assertEqual(result, raw)
        self.assertTrue(observer.report()["stdout_received"])
        self.assertTrue(observer.report()["stderr_received"])

    def test_claude_client_path_uses_a_valid_empty_mcp_configuration(self):
        runtime = {
            "empty_aws_config": "synthetic-config",
            "empty_aws_credentials": "synthetic-credentials",
            "claude_launcher": "synthetic-claude",
            "process_control": "synthetic-control",
        }
        profile = "global.anthropic.claude-haiku-9-9"
        credentials = (
            "AWS_PROFILE",
            "ANTHROPIC_API_KEY",
            "AZURE_OPENAI_API_KEY",
            "INPUT_AWS_BEARER_TOKEN_BEDROCK",
            "OPENAI_API_KEY",
        )

        def captured(command, env, cwd, _control, **kwargs):
            for name in credentials:
                self.assertNotIn(name, env)
            self.assertEqual(command[0], "synthetic-claude")
            self.assertEqual(command[command.index("--model") + 1], "haiku")
            self.assertIn("--strict-mcp-config", command)
            self.assertEqual(
                json.loads(command[command.index("--mcp-config") + 1]),
                {"mcpServers": {}},
            )
            self.assertEqual(command[command.index("--tools") + 1], "Read")
            self.assertEqual(
                command[command.index("--allowedTools") + 1],
                f"Read({cwd / 'fixture.txt'})",
            )
            self.assertEqual(command[command.index("--disallowedTools") + 1], "mcp__*")
            self.assertEqual(command[command.index("--max-turns") + 1], "4")
            self.assertEqual(cwd.parent, self.fixture.parent)
            nonce = (cwd / "fixture.txt").read_text()
            events = copy.deepcopy(self.events)
            events[0]["message"]["model"] = profile
            events[0]["message"]["content"][0]["input"]["file_path"] = "fixture.txt"
            events[1]["message"]["content"][0]["content"] = nonce
            events[2]["message"]["model"] = profile
            events[2]["message"]["content"][0]["text"] = nonce
            events[-1]["result"] = nonce
            events[-1]["modelUsage"] = {}
            raw = b"\n".join(json.dumps(event).encode() for event in events)
            kwargs["diagnostics"].observe("stdout", raw)
            return raw

        with (
            mock.patch.dict(VERIFY["test_model"].__globals__, capture=captured),
            mock.patch.dict(
                os.environ,
                {
                    "PATH": "/usr/bin:/bin",
                    "TMPDIR": str(self.fixture.parent),
                    **dict.fromkeys(credentials, "SYNTHETIC_EXTRA_CREDENTIAL"),
                },
                clear=True,
            ),
        ):
            result = VERIFY["test_model"]("haiku", runtime)
        self.assertTrue(result["tool_round_trip"])
        self.assertTrue(result["response_model_verified"])
        self.assertFalse(result["wire_model_id_verified"])
        self.assertEqual(result["reported_context_windows"], [])

    def test_stream_failures_keep_observations_and_client_exit_code(self):
        canary = "SYNTHETIC_SECRET_NEVER_OUTPUT"
        profile = REPORTED
        runtime = {
            "empty_aws_config": "synthetic-config",
            "empty_aws_credentials": "synthetic-credentials",
            "claude_launcher": "synthetic-client",
            "process_control": "synthetic-control",
        }
        # The stdlib fallback's recursion limit is independent of the C decoder.
        recursive_scanner = vars(json.scanner)["py_make_scanner"]
        with mock.patch.object(json.scanner, "make_scanner", recursive_scanner):
            decoder = json.JSONDecoder()

        def decode(raw):
            return decoder.decode(raw.decode("utf-8"))

        depth = sys.getrecursionlimit() + 32
        cases = (
            (b"not-json", "invalid-client-json"),
            (b"[" * depth + b"0" + b"]" * depth, "invalid-client-json"),
            (
                json.dumps(
                    {"type": "assistant", "message": {"model": "unknown"}}
                ).encode(),
                "response-model-mismatch",
            ),
            (
                json.dumps({"type": "assistant", "message": []}).encode(),
                "invalid-stream",
            ),
            (
                json.dumps(
                    {"type": "assistant", "message": {"model": profile, "content": []}}
                ).encode(),
                "tool-round-trip-unverified",
            ),
            (
                json.dumps(
                    {
                        "type": "assistant",
                        "message": {
                            "model": profile,
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": "call",
                                    "name": "Read",
                                    "input": {"file_path": "\u0000" + canary},
                                }
                            ],
                        },
                    }
                ).encode(),
                "unclassified",
            ),
        )
        for raw, expected_reason in cases:

            def captured(*_args, _raw=raw, **kwargs):
                kwargs["diagnostics"].observe("stdout", _raw)
                kwargs["diagnostics"].observe("stderr", b"synthetic-warning")
                return _raw

            with (
                mock.patch.dict(VERIFY["test_model"].__globals__, capture=captured),
                mock.patch.object(json, "loads", side_effect=decode),
                mock.patch.dict(
                    os.environ,
                    {"PATH": "/usr/bin:/bin", "TMPDIR": str(self.fixture.parent)},
                    clear=True,
                ),
                self.assertRaises(VERIFY["VerificationError"]) as raised,
            ):
                VERIFY["test_model"]("opus", runtime)
            report = VERIFY["failure_report"](raised.exception)
            self.assertEqual(report["reason"], expected_reason)
            if expected_reason == "response-model-mismatch":
                self.assertEqual(
                    report["diagnostics"]["model_identity"]["expected"], "opus"
                )
            self.assertEqual(report["phase"], "stream")
            self.assertEqual(report["returncode"], 0)
            self.assertTrue(report["diagnostics"]["stdout_received"])
            self.assertTrue(report["diagnostics"]["stderr_received"])
            self.assertNotIn(canary.lower(), json.dumps(report).lower())

    def test_failed_model_keeps_completed_model_labels(self):
        with tempfile.TemporaryDirectory() as root:
            runtime_path = Path(root) / "runtime.json"
            runtime_path.write_text(json.dumps({"claude_launcher": "synthetic-claude"}))
            stderr = io.StringIO()
            cases = mock.Mock(
                side_effect=[
                    {"model": "fable", "response_model_verified": True},
                    VERIFY["VerificationError"]("response-model-mismatch"),
                ]
            )
            with (
                mock.patch.dict(VERIFY["main"].__globals__, test_model=cases),
                redirect_stderr(stderr),
            ):
                status = VERIFY["main"]([str(runtime_path), "--run"])
            self.assertEqual(status, 1)
            self.assertEqual(
                cases.call_args.args,
                ("opus", {"claude_launcher": "synthetic-claude"}),
            )
            report = json.loads(stderr.getvalue())
            self.assertEqual(report["model"], "opus")
            self.assertEqual(report["completed_models"], [{"model": "fable"}])
            self.assertEqual(report["phase"], "stream")

    def test_summary_lists_every_model_and_the_remaining_manual_gates(self):
        runtime_path = self.fixture.parent / "runtime.json"
        runtime_path.write_text("{}")
        for extra, models in (
            ([], ["fable", "opus", "sonnet", "haiku"]),
            (["--model", "sonnet"], ["sonnet"]),
        ):
            cases = mock.Mock(
                side_effect=[
                    {
                        "model": model,
                        "tool_round_trip": True,
                        "client_model_label_verified": True,
                        "response_model_verified": True,
                        "wire_model_id_verified": False,
                    }
                    for model in models
                ]
            )
            output = io.StringIO()
            with (
                mock.patch.dict(VERIFY["main"].__globals__, test_model=cases),
                redirect_stdout(output),
            ):
                status = VERIFY["main"]([str(runtime_path), *extra, "--run"])
            report = json.loads(output.getvalue())
            self.assertEqual(status, 0)
            self.assertEqual(report["status"], "base-smoke-passed")
            self.assertEqual([item["model"] for item in report["results"]], models)
            self.assertFalse(report["deployment_ready"])
            self.assertEqual(
                report["manual_gates_remaining"], list(VERIFY["MANUAL_GATES"])
            )

    def test_command_requires_explicit_user_run_confirmation(self):
        with tempfile.TemporaryDirectory() as root:
            runtime = Path(root) / "runtime.json"
            runtime.write_text("{}")
            with mock.patch("subprocess.Popen") as process:
                self.assertRaises(
                    ValueError,
                    VERIFY["main"],
                    [str(runtime)],
                )
            process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
