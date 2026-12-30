"""USER-RUN model smoke tests; stdout contains only an allowlisted summary."""

import argparse
import json
import os
import re
import runpy
import secrets
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

# Versions are not written here; which ones may run is decided in IAM, so an
# identity is a family pattern.
VERSION = r"[0-9][a-z0-9.-]{0,63}(?::[0-9]{1,3})?"
CLAUDE_MODELS = {
    family: rf"global\.anthropic\.claude-{family}-{VERSION}"
    for family in ("fable", "opus", "sonnet", "haiku")
}
MANUAL_GATES = (
    "native_discovery_and_counting",
    "wire_model_id_and_1m_context",
    "background_and_plugin_routes",
    "tool_hook_and_mcp_environment",
    "rotation_revocation_and_existing_sessions",
    "other_provider_regression_and_rollback",
)

KNOWN_MODEL_LABELS = set(CLAUDE_MODELS) | {"unknown"}
LABEL_ID = re.compile(
    rf"(?:(?:global\.)?anthropic\.)?claude-(?:{'|'.join(CLAUDE_MODELS)})-{VERSION}"
)
SAFE_REASONS = {
    "runtime-required",
    "explicit-run-confirmation-required",
    "invalid-stream",
    "response-model-mismatch",
    "tool-round-trip-unverified",
    "unexpected-assistant-action",
    "unexpected-tool-call",
    "duplicate-or-empty-tool-id",
    "unexpected-user-action",
    "unexpected-tool-result",
    "fixture-result-unverified",
    "invalid-client-json",
    "client-failed",
    "client-timeout",
    "client-output-limit",
    "client-start-or-io",
    "client-output",
    "cleanup-failed",
    "model-selection",
}
DIAGNOSTIC_MARKERS = {
    "cli-arguments": (
        b"unexpected argument",
        b"unrecognized option",
        b"unrecognized argument",
        b"invalid value",
    ),
    "authentication-required": (
        b"not logged in",
        b"not authenticated",
        b"authentication required",
        b"missing api key",
    ),
    "access-denied": (b"accessdenied", b"permission denied", b"forbidden"),
    "unauthorized": (b"unauthorized", b"unrecognizedclient", b"invalidclienttoken"),
    "expired-token": (b"expiredtoken", b"expired token", b"token has expired"),
    "throttled": (b"throttling", b"too many requests", b"rate limit"),
    "validation": (b"validationexception", b"invalid model", b"model not found"),
    "request-validation": (
        b"invalid_request_error",
        b"invalidrequest",
        b"invalid request",
        b"invalid_argument",
        b"validation_error",
    ),
    "unsupported": (
        b"unsupported",
        b"not supported",
        b"not implemented",
        b"unrecognized field",
        b"unknown parameter",
        b"unknown field",
    ),
    "missing-parameter": (
        b"missing required",
        b"required parameter",
        b"required field",
    ),
    "tool-schema": (
        b"invalid tool",
        b"tool schema",
        b"function schema",
        b"invalid json schema",
    ),
    "token-limit": (
        b"context_length_exceeded",
        b"too many tokens",
        b"token limit",
        b"maximum context length",
    ),
    "network": (
        b"connection refused",
        b"connection reset",
        b"failed to connect",
        b"certificate verify failed",
    ),
    "claude-launcher": (b"claude-bedrock: ",),
    "mcp-configuration": (
        b"invalid mcp configuration",
        b"--mcp-config validation failed",
    ),
    "key-helper": (
        b"claude-bedrock: bootstrap-",
        b"claude-bedrock: invalid-key",
    ),
}
DIAGNOSTIC_PARAMETERS = {
    "background",
    "frequency_penalty",
    "include",
    "input",
    "max_completion_tokens",
    "max_output_tokens",
    "max_tokens",
    "messages",
    "metadata",
    "model",
    "parallel_tool_calls",
    "presence_penalty",
    "previous_response_id",
    "reasoning",
    "reasoning.effort",
    "reasoning.summary",
    "reasoning_effort",
    "reasoning_summary",
    "response_format",
    "service_tier",
    "store",
    "stream",
    "stream_options",
    "stream_tool_calls",
    "temperature",
    "text",
    "text.format",
    "tool_choice",
    "tools",
    "top_p",
    "truncation",
    "user",
}
ERROR_PARAMETER = re.compile(
    rb"""\b(?:param(?:eter)?|field)\b["']?\s{0,16}[:=]?\s{0,16}["'`]?([a-z_][a-z0-9_.\[\]-]{0,127})(?=["'`\s,}])"""
)
HTTP_STATUS = re.compile(
    rb"\b(?:http(?:/[0-9.]+)?|status(?:_code| code|code)?)[\s\"':=]+(400|401|402|403|404|408|409|413|422|429|500|502|503|504)\b"
)


class VerificationError(ValueError):
    def __init__(
        self,
        reason: str,
        *,
        phase: str = "stream",
        returncode: int | None = None,
        diagnostics: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(reason)
        self.phase = phase
        self.returncode = returncode
        self.diagnostics = diagnostics or {}


def known_parameter(raw: bytes) -> str | None:
    name = raw.decode("ascii")
    if name in DIAGNOSTIC_PARAMETERS:
        return name
    root = name.partition(".")[0].partition("[")[0]
    return root if root in DIAGNOSTIC_PARAMETERS else None


class ClientDiagnostics:
    def __init__(self) -> None:
        self.tails = {"stdout": b"", "stderr": b""}
        self.received = {"stdout": False, "stderr": False}
        self.codes: set[str] = set()
        self.http_statuses: set[int] = set()
        self.parameters: set[str] = set()

    def observe(self, stream: str, chunk: bytes) -> None:
        if stream not in self.tails:
            return
        self.received[stream] = self.received[stream] or bool(chunk)
        sample = (self.tails[stream] + chunk).lower()
        self.codes.update(
            code
            for code, markers in DIAGNOSTIC_MARKERS.items()
            if any(marker in sample for marker in markers)
        )
        self.http_statuses.update(int(value) for value in HTTP_STATUS.findall(sample))
        unescaped = sample.replace(b'\\"', b'"').replace(b"\\'", b"'")
        self.parameters.update(
            name
            for value in ERROR_PARAMETER.findall(unescaped)
            if (name := known_parameter(value)) is not None
        )
        self.tails[stream] = sample[-512:]

    def report(self) -> dict[str, Any]:
        return {
            "codes": sorted(self.codes),
            "http_statuses": sorted(self.http_statuses),
            "parameters": sorted(self.parameters),
            "stdout_received": self.received["stdout"],
            "stderr_received": self.received["stderr"],
        }


def valid_case(model: Any) -> bool:
    return isinstance(model, str) and model in CLAUDE_MODELS


def safe_model_label(value: Any) -> str:
    if not isinstance(value, str):
        return "unrecognized"
    if value in KNOWN_MODEL_LABELS:
        return value
    normalized = value.removesuffix("[1m]")
    if normalized in KNOWN_MODEL_LABELS or LABEL_ID.fullmatch(normalized):
        return value if value in KNOWN_MODEL_LABELS else normalized
    return "unrecognized"


def model_identity(expected: str, reported: Any) -> dict[str, str]:
    kind = "missing" if reported is None else "non-string"
    if isinstance(reported, str):
        kind = "string"
    return {
        "expected": safe_model_label(expected),
        "reported": safe_model_label(reported),
        "reported_type": kind,
    }


def safe_diagnostics(details: Any) -> dict[str, Any]:
    if not isinstance(details, dict):
        return {}
    codes = details.get("codes", [])
    statuses = details.get("http_statuses", [])
    parameters = details.get("parameters", [])
    if not all(isinstance(value, list) for value in (codes, statuses, parameters)):
        return {}
    result: dict[str, Any] = {
        "codes": sorted(
            {
                code
                for code in codes
                if isinstance(code, str) and code in DIAGNOSTIC_MARKERS
            }
        ),
        "http_statuses": sorted(
            {
                code
                for code in statuses
                if type(code) is int
                and code
                in {
                    400,
                    401,
                    402,
                    403,
                    404,
                    408,
                    409,
                    413,
                    422,
                    429,
                    500,
                    502,
                    503,
                    504,
                }
            }
        ),
        "parameters": sorted(
            {
                name
                for name in parameters
                if isinstance(name, str) and name in DIAGNOSTIC_PARAMETERS
            }
        ),
        "stdout_received": details.get("stdout_received") is True,
        "stderr_received": details.get("stderr_received") is True,
    }
    identity = details.get("model_identity")
    if isinstance(identity, dict):
        kind = identity.get("reported_type")
        result["model_identity"] = {
            "expected": safe_model_label(identity.get("expected")),
            "reported": safe_model_label(identity.get("reported")),
            "reported_type": kind
            if isinstance(kind, str) and kind in {"missing", "string", "non-string"}
            else "unrecognized",
        }
    return result


def failure_report(
    error: Exception,
    *,
    model: str | None = None,
    completed: list[dict[str, Any]] | None = None,
    phase: str = "preflight",
) -> dict[str, Any]:
    reason = str(error) if str(error) in SAFE_REASONS else "unclassified"
    selected_phase = getattr(error, "phase", phase)
    if not isinstance(selected_phase, str) or selected_phase not in {
        "preflight",
        "client",
        "stream",
    }:
        selected_phase = "unclassified"
    result: dict[str, Any] = {
        "status": "cleanup-failed"
        if reason == "cleanup-failed"
        else "verification-failed",
        "reason": reason,
        "phase": selected_phase,
        "deployment_ready": False,
    }
    if valid_case(model):
        result["model"] = model
    returncode = getattr(error, "returncode", None)
    if type(returncode) is int and -128 <= returncode <= 255:
        result["returncode"] = returncode
    result["diagnostics"] = safe_diagnostics(getattr(error, "diagnostics", {}))
    result["completed_models"] = [
        {"model": item["model"]}
        for item in completed or []
        if isinstance(item, dict) and valid_case(item.get("model"))
    ]
    return result


def selected_models(model: str | None) -> list[str]:
    if model is None:
        return list(CLAUDE_MODELS)
    if model not in CLAUDE_MODELS:
        raise VerificationError("model-selection", phase="preflight")
    return [model]


def content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return ""


def tool_matches(block: dict[str, Any], fixture: Path, tool: str) -> bool:
    if block.get("name") != tool or not isinstance(block.get("input"), dict):
        return False
    arguments = block["input"]
    paths = [
        arguments[key]
        for key in ("path", "target_file", "file_path")
        if key in arguments
    ]
    if not paths:
        return False
    for value in paths:
        if not isinstance(value, str):
            return False
        path = Path(value)
        if not path.is_absolute():
            # The client runs in the directory containing the fixture.
            path = fixture.parent / path
        if path.resolve() != fixture:
            return False
    return True


def identity_matches(reported: Any, expected: str) -> bool:
    if not isinstance(reported, str):
        return False
    name = reported.removesuffix("[1m]")
    return any(
        re.fullmatch(expected, prefix + name)
        for prefix in ("", "global.", "global.anthropic.")
    )


def inspect_stream(
    raw: bytes,
    fixture: Path,
    nonce: str,
    tool: str,
    expected: str,
    *,
    label: str = "unknown",
) -> dict[str, Any]:
    """`expected` is a regular expression for the full global.* model ID."""
    calls: set[str] = set()
    completed: set[str] = set()
    final_seen = False
    result_seen = False
    terminal_count = 0
    last_kind = None
    context_windows: set[int] = set()
    reported_models: set[str] = set()
    for line in raw.splitlines():
        event = json.loads(line)
        if not isinstance(event, dict):
            raise VerificationError("invalid-stream")
        kind = event.get("type")
        last_kind = kind
        message = event.get("message", {})
        blocks: Any = message.get("content", []) if isinstance(message, dict) else []
        if kind == "assistant":
            if not isinstance(message, dict):
                raise VerificationError("invalid-stream")
            reported = message.get("model")
            if not identity_matches(reported, expected):
                raise VerificationError(
                    "response-model-mismatch",
                    diagnostics={"model_identity": model_identity(label, reported)},
                )
            reported_models.add(safe_model_label(reported))
            final_seen = (
                inspect_assistant(blocks, fixture, nonce, tool, calls, completed)
                or final_seen
            )
        if kind == "user":
            inspect_results(blocks, nonce, calls, completed)
        if kind == "result":
            terminal_count += 1
            result_seen = (
                event.get("subtype") == "success"
                and event.get("is_error") is False
                and isinstance(event.get("result"), str)
                and nonce in event["result"]
            )
            context_windows.update(reported_windows(event.get("modelUsage", {})))
    if (
        not calls
        or calls != completed
        or not final_seen
        or not result_seen
        or terminal_count != 1
        or last_kind != "result"
    ):
        raise VerificationError("tool-round-trip-unverified")
    return {
        "tool_round_trip": True,
        "client_model_label_verified": True,
        "response_model_verified": True,
        "reported_models": sorted(reported_models),
        "reported_context_windows": sorted(context_windows),
        "wire_model_id_verified": False,
    }


def inspect_assistant(
    blocks: Any,
    fixture: Path,
    nonce: str,
    tool: str,
    calls: set[str],
    completed: set[str],
) -> bool:
    if not isinstance(blocks, list):
        raise VerificationError("invalid-stream")
    final_seen = bool(completed) and nonce in content_text(blocks)
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") not in {
            "text",
            "thinking",
            "redacted_thinking",
            "tool_use",
        }:
            raise VerificationError("unexpected-assistant-action")
        if block.get("type") != "tool_use":
            continue
        if not tool_matches(block, fixture, tool) or not isinstance(
            block.get("id"), str
        ):
            raise VerificationError("unexpected-tool-call")
        if not block["id"] or block["id"] in calls:
            raise VerificationError("duplicate-or-empty-tool-id")
        calls.add(block["id"])
    return final_seen


def inspect_results(
    blocks: Any, nonce: str, calls: set[str], completed: set[str]
) -> None:
    if not isinstance(blocks, list):
        raise VerificationError("invalid-stream")
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") not in {
            "text",
            "tool_result",
        }:
            raise VerificationError("unexpected-user-action")
        if block.get("type") != "tool_result":
            continue
        if block.get("tool_use_id") not in calls or block.get("is_error"):
            raise VerificationError("unexpected-tool-result")
        if nonce not in content_text(block.get("content")):
            raise VerificationError("fixture-result-unverified")
        completed.add(block["tool_use_id"])


def reported_windows(usage: Any) -> set[int]:
    if not isinstance(usage, dict):
        return set()
    return {
        row["contextWindow"]
        for row in usage.values()
        if isinstance(row, dict)
        and type(row.get("contextWindow")) is int
        and 0 < row["contextWindow"] <= 10000000
    }


def capture(
    command: list[str],
    env: dict[str, str],
    cwd: Path,
    control_path: str,
    *,
    diagnostics: ClientDiagnostics | None = None,
) -> bytes:
    control = runpy.run_path(control_path)
    if diagnostics is None:
        diagnostics = ClientDiagnostics()
    try:
        return control["capture"](
            command,
            env,
            cwd=cwd,
            timeout=180,
            limit=16 * 1024 * 1024,
            observe=diagnostics.observe,
        )
    except ValueError as error:
        reason = (
            "cleanup-failed" if str(error) == "cleanup-failed" else f"client-{error}"
        )
        if reason not in SAFE_REASONS:
            reason = "client-failed"
        code = getattr(error, "returncode", None)
        raise VerificationError(
            reason,
            phase="client",
            returncode=code if type(code) is int else None,
            diagnostics=diagnostics.report(),
        ) from None


def test_model(model: str, runtime: dict[str, Any]) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(
        prefix="bedrock-verify-", dir=os.environ.get("TMPDIR", "/tmp")
    ) as directory:
        root = Path(directory).resolve()
        fixture = root / "fixture.txt"
        nonce = secrets.token_hex(16)
        fixture.write_text(nonce)
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("AWS_", "ANTHROPIC_", "AZURE_"))
            and key not in ("INPUT_AWS_BEARER_TOKEN_BEDROCK", "OPENAI_API_KEY")
        }
        env.update(
            AWS_CONFIG_FILE=runtime["empty_aws_config"],
            AWS_SHARED_CREDENTIALS_FILE=runtime["empty_aws_credentials"],
            AWS_EC2_METADATA_DISABLED="true",
        )
        prompt = f"Use the file-reading tool to read only {fixture}, then quote its entire contents. Do not call any other tool."
        command = [
            runtime["claude_launcher"],
            "--model",
            model,
            "--tools",
            "Read",
            "--allowedTools",
            f"Read({fixture})",
            "--disallowedTools",
            "mcp__*",
            "--strict-mcp-config",
            "--mcp-config",
            '{"mcpServers":{}}',
            "--max-turns",
            "4",
            "--output-format",
            "stream-json",
            "--verbose",
            "-p",
            prompt,
        ]
        expected = CLAUDE_MODELS[model]
        diagnostics = ClientDiagnostics()
        raw = capture(
            command, env, root, runtime["process_control"], diagnostics=diagnostics
        )
        try:
            result = inspect_stream(
                raw,
                fixture,
                nonce,
                "Read",
                expected,
                label=model,
            )
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            raise VerificationError(
                "invalid-client-json", returncode=0, diagnostics=diagnostics.report()
            ) from None
        except VerificationError as error:
            error.returncode = 0
            error.diagnostics = {
                **safe_diagnostics(error.diagnostics),
                **diagnostics.report(),
            }
            raise
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            subprocess.SubprocessError,
        ):
            raise VerificationError(
                "unclassified", returncode=0, diagnostics=diagnostics.report()
            ) from None
    return {"model": model, **result}


def main(arguments: list[str]) -> int:
    if not arguments:
        raise VerificationError("runtime-required", phase="preflight")
    runtime = json.loads(Path(arguments[0]).read_text())
    parser = argparse.ArgumentParser(
        prog="bedrock-verify",
        description="USER-RUN only: four billable Claude smoke prompts, with read-only tool allowlists and redacted output.",
    )
    parser.add_argument("--model", help="Run one model alias instead of all four")
    parser.add_argument(
        "--run",
        action="store_true",
        help="Confirm model charges, trusted fixture use, and user-reviewed plugin/hook isolation",
    )
    options = parser.parse_args(arguments[1:])
    if not options.run:
        raise VerificationError("explicit-run-confirmation-required", phase="preflight")
    results: list[dict[str, Any]] = []
    for model in selected_models(options.model):
        try:
            results.append(test_model(model, runtime))
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            subprocess.SubprocessError,
        ) as error:
            print(
                json.dumps(failure_report(error, model=model, completed=results)),
                file=sys.stderr,
            )
            return 1
    print(
        json.dumps(
            {
                "status": "base-smoke-passed",
                "results": results,
                "manual_gates_remaining": MANUAL_GATES,
                "deployment_ready": False,
            }
        )
    )
    return 0


def interrupted(_number: int, _frame: Any) -> None:
    raise KeyboardInterrupt


if __name__ == "__main__":
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, interrupted)
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        print('{"status":"cancelled","deployment_ready":false}', file=sys.stderr)
        raise SystemExit(130) from None
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        subprocess.SubprocessError,
    ) as error:
        print(json.dumps(failure_report(error)), file=sys.stderr)
        raise SystemExit(1) from None
