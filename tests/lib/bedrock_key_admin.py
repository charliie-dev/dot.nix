"""Offline only: python3 -I -B tests/lib/bedrock_key_admin.py.

Workflow tests use a fake runner (Doppler and the Bedrock check) and a synthetic
HOME. Process tests run only this interpreter; no Doppler, AWS or curl request runs.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.dont_write_bytecode = True
SOURCE = Path(__file__).resolve().parents[2] / "conf.d/bedrock-api-key/key_admin.py"
SPEC = importlib.util.spec_from_file_location("synthetic_bedrock_key_admin", SOURCE)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Missing required key-admin fixture")
ADMIN = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ADMIN
SPEC.loader.exec_module(ADMIN)

A = "synthetic-prior-A-not-a-real-key"
B = "synthetic-candidate-B-not-a-real-key"
TOKEN = "synthetic-user-token-not-a-real-token"
STORE = f"/nix/store/{'0' * 32}"
RUNTIME = {
    "doppler_binary": f"{STORE}-doppler-3.77.1/bin/doppler",
    "project": "dot-nix",
    "doppler_config": "dev_personal",
    "api_host": "https://api.doppler.com",
    "curl_binary": f"{STORE}-curl-8.17.0-bin/bin/curl",
    "ca_bundle": f"{STORE}-nss-cacert-3.117/etc/ssl/certs/ca-bundle.crt",
    "bedrock_probe_url": "https://bedrock.ap-northeast-1.amazonaws.com/inference-profiles?maxResults=1",
}


def ok(value: object) -> Any:
    return ADMIN.CommandResult(0, json.dumps(value).encode())


class Fake:
    """Doppler holding one secret, plus the Bedrock check answering an HTTP status."""

    def __init__(self) -> None:
        self.value: str | None = A
        self.status = b"200"
        self.commit = True
        self.set_result = ADMIN.CommandResult(0)
        self.calls: list[tuple[str, tuple[str, ...], bytes, dict[str, str]]] = []

    def __call__(self, argv, payload, environment, _timeout):
        if argv[0] == RUNTIME["curl_binary"]:
            self.calls.append(("probe", argv, payload, dict(environment)))
            return ADMIN.CommandResult(0, self.status)
        operation = argv[argv.index("secrets") + 1]
        self.calls.append((operation, argv, payload, dict(environment)))
        if operation == "get":
            if self.value is None:
                return ok({})
            return ok({ADMIN.SECRET: {"raw": self.value, "computed": self.value}})
        if self.commit:
            self.value = payload.decode("ascii")
        return self.set_result

    def operations(self) -> list[str]:
        return [call[0] for call in self.calls]


class AdminFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        (self.home / ".doppler").mkdir(mode=0o700)
        (self.home / ".doppler/.doppler.yaml").write_text("synthetic: true\n")
        (self.home / ".doppler/.doppler.yaml").chmod(0o600)
        self.runtime_path = self.home / "runtime.json"
        self.runtime_path.write_text(json.dumps(RUNTIME))
        self.runtime = ADMIN.load_runtime(str(self.runtime_path))
        self.fake = Fake()
        self.answers = ["LOGIN", B]

    def administer(self) -> Any:
        answers = iter(self.answers)
        return ADMIN.administer(
            self.runtime,
            runner=self.fake,
            prompt=lambda _text: next(answers),
            environ={"HOME": str(self.home), "DOPPLER_TOKEN": "ambient-must-not-pass"},
        )

    def assert_redacted(self, report: Any) -> None:
        text = json.dumps(report.output())
        for secret in (A, B, TOKEN):
            self.assertNotIn(secret, text)


class RuntimeAndInput(AdminFixture):
    def test_runtime_pins_project_config_host_and_store_paths(self):
        for key, value in (
            ("project", "other"),
            ("api_host", "https://api.example.invalid"),
            ("doppler_binary", "/usr/local/bin/doppler"),
            ("curl_binary", "/usr/bin/curl"),
            ("bedrock_probe_url", "https://bedrock.example.invalid/inference-profiles?maxResults=1"),
            ("unexpected", "field"),
        ):  # fmt: skip
            with self.subTest(key=key):
                self.runtime_path.write_text(json.dumps(RUNTIME | {key: value}))
                with self.assertRaisesRegex(ADMIN.Stop, "invalid_runtime"):
                    ADMIN.load_runtime(str(self.runtime_path))

    def test_candidate_format_is_opaque_bounded_printable_ascii(self):
        for value in (
            "",
            " ",
            "a b",
            "key\n",
            "非ascii",
            '{"k":1}',
            "[1]",
            '"q"',
            "a" * 4097,
        ):
            with self.assertRaisesRegex(ADMIN.Stop, "invalid_input"):
                ADMIN.opaque(value)
        self.assertEqual(ADMIN.opaque(B), B.encode())

    def test_doppler_config_must_be_private_and_owned(self):
        (self.home / ".doppler").chmod(0o755)
        report = self.administer()
        self.assertEqual(report.reason, "user_config_permissions")
        self.assertEqual(self.fake.calls, [])

    def test_unknown_auth_mode_declines_before_any_command(self):
        self.answers = ["MAYBE", B]
        self.assertEqual(self.administer().reason, "user_declined")
        self.assertEqual(self.fake.calls, [])


class Upload(AdminFixture):
    def test_verified_candidate_is_written_by_stdin_and_read_back(self):
        report = self.administer()
        self.assertEqual(
            (report.commit_state, report.reason),
            ("confirmed_committed", "committed_and_read_back"),
        )
        self.assertEqual(self.fake.operations(), ["get", "probe", "set", "get"])
        self.assertEqual(self.fake.value, B)
        for operation, argv, payload, environment in self.fake.calls:
            self.assertNotIn(B, " ".join(argv))
            self.assertNotIn("ambient-must-not-pass", json.dumps(environment))
            if operation != "probe":
                self.assertEqual(
                    argv[-4:], ("--project", "dot-nix", "--config", "dev_personal")
                )
                self.assertEqual(set(environment), {"HOME", "PATH", "LANG", "NO_COLOR"})
        write = self.fake.calls[2]
        self.assertEqual(write[2], B.encode())
        self.assertTrue(report.output()["candidate_verified_with_bedrock"])
        self.assert_redacted(report)

    def test_bedrock_check_uses_pinned_path_and_keeps_bearer_off_argv(self):
        self.administer()
        _operation, argv, payload, environment = self.fake.calls[1]
        self.assertEqual(argv[:2], (RUNTIME["curl_binary"], "-q"))
        self.assertEqual(argv[-1], RUNTIME["bedrock_probe_url"])
        for flag, value in (
            ("--cacert", RUNTIME["ca_bundle"]),
            ("--noproxy", "*"),
            ("--header", "@-"),
            ("--proto", "=https"),
        ):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        self.assertEqual(payload, b"Authorization: Bearer " + B.encode() + b"\n")
        self.assertEqual(set(environment), {"PATH", "LANG"})

    def test_candidate_rejected_by_bedrock_is_never_written(self):
        for status, reason in (
            (b"403", "candidate_rejected"),
            (b"401", "candidate_rejected"),
            (b"500", "candidate_unverified"),
            (b"000", "candidate_unverified"),
        ):
            with self.subTest(status=status):
                self.fake = Fake()
                self.fake.status = status
                report = self.administer()
                self.assertEqual(report.reason, reason)
                self.assertEqual(report.commit_state, "confirmed_not_submitted")
                self.assertFalse(report.write_attempted)
                self.assertNotIn("set", self.fake.operations())
                self.assertEqual(self.fake.value, A)

    def test_probe_failure_to_run_is_unverified_not_written(self):
        def runner(argv, payload, environment, timeout):
            if argv[0] == RUNTIME["curl_binary"]:
                return ADMIN.CommandResult(failure="timeout")
            return self.fake(argv, payload, environment, timeout)

        answers = iter(self.answers)
        report = ADMIN.administer(
            self.runtime, runner=runner, prompt=lambda _t: next(answers),
            environ={"HOME": str(self.home)},
        )  # fmt: skip
        self.assertEqual(report.reason, "candidate_unverified")
        self.assertNotIn("set", self.fake.operations())

    def test_rerun_reports_already_current_without_probe_or_write(self):
        self.fake.value = B
        report = self.administer()
        self.assertEqual(report.commit_state, "already_current")
        self.assertEqual(self.fake.operations(), ["get"])
        self.assertEqual(
            report.output()["next_step"], "user_restart_clients_keep_previous_key"
        )

    def test_absent_secret_is_reported_and_written(self):
        self.fake.value = None
        report = self.administer()
        self.assertIs(report.previous_present, False)
        self.assertEqual(report.commit_state, "confirmed_committed")

    def test_write_outcome_is_decided_by_read_back(self):
        cases = (
            (True, ADMIN.CommandResult(failure="timeout"), "confirmed_committed", "committed_and_read_back"),
            (False, ADMIN.CommandResult(failure="timeout"), "unknown", "timeout"),
            (False, ADMIN.CommandResult(0), "unknown", "value_mismatch"),
            (False, ADMIN.CommandResult(1, b"", b"Unauthorized"), "unknown", "permission_or_authentication"),
            (False, ADMIN.CommandResult(started=False, failure="executable_unavailable"), "confirmed_not_submitted", "executable_unavailable"),
        )  # fmt: skip
        for commit, result, state, reason in cases:
            with self.subTest(state=state, reason=reason):
                self.fake = Fake()
                self.fake.commit = commit
                self.fake.set_result = result
                report = self.administer()
                self.assertEqual((report.commit_state, report.reason), (state, reason))
                self.assert_redacted(report)

    def test_token_mode_passes_token_only_in_doppler_env(self):
        self.answers = ["TOKEN", TOKEN, B]
        report = self.administer()
        self.assertEqual(report.commit_state, "confirmed_committed")
        for operation, argv, _payload, environment in self.fake.calls:
            self.assertNotIn(TOKEN, " ".join(argv))
            if operation == "probe":
                self.assertNotIn("DOPPLER_TOKEN", environment)
            else:
                self.assertEqual(environment["DOPPLER_TOKEN"], TOKEN)
                self.assertIn("--no-read-env=false", argv)
        self.assert_redacted(report)

    def test_unreadable_or_malformed_current_value_stops_before_probe(self):
        for body in ({"OTHER": {}}, {ADMIN.SECRET: {"raw": A, "computed": B}}, [A]):
            with self.subTest(body=body):
                self.fake = Fake()
                original = self.fake.__call__

                def runner(argv, payload, env, timeout, body=body, original=original):
                    if "get" in argv:
                        return ok(body)
                    return original(argv, payload, env, timeout)

                answers = iter(self.answers)
                report = ADMIN.administer(
                    self.runtime, runner=runner,
                    prompt=lambda _t, answers=answers: next(answers),
                    environ={"HOME": str(self.home)},
                )  # fmt: skip
                self.assertIn(report.reason, {"invalid_response", "unreadable_secret"})
                self.assertEqual(self.fake.operations(), [])


class Process(AdminFixture):
    def test_run_command_delivers_stdin_and_classifies_failures(self):
        python = (sys.executable, "-I", "-c")
        echo = ADMIN.run_command(
            (*python, "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"),
            B.encode(), {"PATH": "/usr/bin:/bin"}, 5,
        )  # fmt: skip
        self.assertEqual((echo.returncode, echo.stdout), (0, B.encode()))
        slow = ADMIN.run_command((*python, "import time;time.sleep(5)"), b"", {}, 0.2)
        self.assertEqual(slow.failure, "timeout")
        missing = ADMIN.run_command((str(self.home / "absent"),), b"", {}, 1)
        self.assertEqual(
            (missing.started, missing.failure), (False, "executable_unavailable")
        )

    def test_main_prints_only_the_redacted_report(self):
        stdout = io.StringIO()
        with (
            contextlib.redirect_stdout(stdout),
            mock.patch.object(ADMIN, "administer", side_effect=lambda _r: ADMIN.Report("confirmed_committed", "committed_and_read_back")),
        ):  # fmt: skip
            status = ADMIN.main([str(self.runtime_path)])
        self.assertEqual(status, 0)
        self.assertEqual(
            json.loads(stdout.getvalue())["commit_state"], "confirmed_committed"
        )
        for argv in (
            [],
            [str(self.runtime_path), "restore"],
            [str(self.runtime_path), "confirm"],
        ):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(ADMIN.main(argv), 2)
            self.assertEqual(
                json.loads(stdout.getvalue())["reason"], "invalid_arguments"
            )

    def test_unexpected_exception_text_is_never_reported(self):
        def runner(*_args):
            raise RuntimeError(B)

        answers = iter(self.answers)
        report = ADMIN.administer(
            self.runtime, runner=runner, prompt=lambda _t: next(answers),
            environ={"HOME": str(self.home)},
        )  # fmt: skip
        self.assertEqual(report.reason, "internal_error")
        self.assert_redacted(report)

    def test_hidden_input_requires_a_terminal(self):
        with (
            mock.patch.object(ADMIN.getpass, "getpass", side_effect=EOFError),
            self.assertRaisesRegex(ADMIN.Stop, "input_unavailable"),
        ):
            ADMIN.hidden_input("prompt")
        self.assertTrue(os.name == "posix")


if __name__ == "__main__":
    unittest.main(verbosity=2)
