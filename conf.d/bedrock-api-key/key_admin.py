"""User-run only: python3 -I key_admin.py <public-runtime.json> [upload].

Replaces AWS_BEARER_TOKEN_BEDROCK in dot-nix/dev_personal with a candidate key typed
into a hidden prompt. The candidate reaches Doppler and the Bedrock check only through
stdin, never argv. Before writing, the candidate must pass one cheap Bedrock call
(ListInferenceProfiles, maxResults=1) on the pinned regional endpoint; a key AWS
rejects is never stored. After writing, the stored value is read back.

Rerunning after a timeout or an unknown result is the confirmation: if the stored key
already equals the candidate, the report says already_current and nothing is written.
Restoring a previous key is the same upload with that key. Doppler uses the operator's
existing login, or a hidden user token. No result authorizes revoking either AWS key.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import stat
import subprocess
import sys
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

SECRET = "AWS_BEARER_TOKEN_BEDROCK"
PROJECT = "dot-nix"
CONFIG = "dev_personal"
API_HOST = "https://api.doppler.com"
MAX_SECRET = 4096
MAX_RUNTIME = 8192
MAX_OUTPUT = 1024 * 1024
COMMAND_TIMEOUT = 15.0
STORE = r"/nix/store/[0-9a-df-np-sv-z]{32}-[^/\s]+"
PATTERNS = {
    "doppler_binary": re.compile(STORE + r"/bin/doppler"),
    "curl_binary": re.compile(STORE + r"/bin/curl"),
    "ca_bundle": re.compile(STORE + r"/etc/ssl/certs/ca-bundle\.crt"),
    "bedrock_probe_url": re.compile(
        r"https://bedrock\.[a-z]{2}(-[a-z]+)+-\d\.amazonaws\.com"
        r"/inference-profiles\?maxResults=1"
    ),
}
REASONS = frozenset(
    {
        "committed_and_read_back",
        "already_current",
        "invalid_arguments",
        "invalid_runtime",
        "invalid_input",
        "input_unavailable",
        "user_declined",
        "user_config_unavailable",
        "user_config_permissions",
        "executable_unavailable",
        "local_permission_denied",
        "permission_or_authentication",
        "cli_error",
        "invalid_response",
        "unreadable_secret",
        "candidate_rejected",
        "candidate_unverified",
        "value_mismatch",
        "timeout",
        "cancelled",
        "output_limit",
        "internal_error",
    }
)


class Stop(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason if reason in REASONS else "internal_error"
        super().__init__(self.reason)


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise Stop("invalid_response")
        result[key] = value
    return result


def parse_object(raw: bytes) -> dict[str, object]:
    if len(raw) > MAX_OUTPUT:
        raise Stop("output_limit")
    try:
        value = json.loads(raw, object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError):
        raise Stop("invalid_response") from None
    if not isinstance(value, dict):
        raise Stop("invalid_response")
    return value


def opaque(value: object, reason: str = "invalid_input") -> bytes:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= MAX_SECRET
        or value.startswith(("{", "[", '"'))
        or any(ord(char) < 33 or ord(char) > 126 for char in value)
    ):
        raise Stop(reason)
    return value.encode("ascii")


@dataclass(frozen=True)
class Runtime:
    doppler_binary: str
    curl_binary: str
    ca_bundle: str
    bedrock_probe_url: str


def load_runtime(path: str) -> Runtime:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise Stop("invalid_runtime")
            data = parse_object(stream.read(MAX_RUNTIME + 1))
        pinned = {"project": PROJECT, "doppler_config": CONFIG, "api_host": API_HOST}
        if set(data) != set(pinned) | set(PATTERNS):
            raise Stop("invalid_runtime")
        if any(data[key] != value for key, value in pinned.items()):
            raise Stop("invalid_runtime")
        for key, pattern in PATTERNS.items():
            if not isinstance(data[key], str) or not pattern.fullmatch(data[key]):
                raise Stop("invalid_runtime")
        return Runtime(**{key: str(data[key]) for key in PATTERNS})
    except (OSError, ValueError, TypeError, Stop):
        raise Stop("invalid_runtime") from None


def hidden_input(prompt: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt, stream=sys.stderr)
        except (getpass.GetPassWarning, EOFError, OSError):
            raise Stop("input_unavailable") from None


@dataclass(frozen=True)
class CommandResult:
    returncode: int | None = None
    stdout: bytes = field(default=b"", repr=False)
    stderr: bytes = field(default=b"", repr=False)
    started: bool = True
    failure: str | None = None


Runner = Callable[[tuple[str, ...], bytes, Mapping[str, str], float], CommandResult]


def run_command(
    argv: tuple[str, ...],
    payload: bytes,
    environment: Mapping[str, str],
    timeout: float,
) -> CommandResult:
    # doppler and curl are single processes; subprocess.run kills the child on
    # timeout or interruption, so no process-group handling is needed here.
    try:
        done = subprocess.run(
            argv, input=payload, capture_output=True, env=dict(environment),
            cwd="/", timeout=timeout, check=False,
        )  # fmt: skip
    except FileNotFoundError:
        return CommandResult(started=False, failure="executable_unavailable")
    except PermissionError:
        return CommandResult(started=False, failure="local_permission_denied")
    except subprocess.TimeoutExpired:
        return CommandResult(failure="timeout")
    except OSError:
        return CommandResult(failure="internal_error")
    return CommandResult(done.returncode, done.stdout, done.stderr)


def classify(result: CommandResult) -> str:
    if result.failure is not None:
        return result.failure
    if len(result.stdout) + len(result.stderr) > MAX_OUTPUT:
        return "output_limit"
    if result.returncode == 0:
        return "ok"
    lowered = result.stderr.lower()
    hints = (b"permission", b"forbidden", b"unauthorized", b"token", b"authentication")
    return (
        "permission_or_authentication"
        if any(hint in lowered for hint in hints)
        else "cli_error"
    )


def user_environment(
    environ: Mapping[str, str], prompt: Callable[[str], str]
) -> dict[str, str]:
    home = environ.get("HOME", "")
    if not home.startswith("/") or any(ord(char) < 32 for char in home):
        raise Stop("user_config_unavailable")
    directory = Path(home) / ".doppler"
    try:
        infos = (directory.lstat(), (directory / ".doppler.yaml").lstat())
    except OSError:
        raise Stop("user_config_unavailable") from None
    if not stat.S_ISDIR(infos[0].st_mode) or not stat.S_ISREG(infos[1].st_mode):
        raise Stop("user_config_permissions")
    if any(info.st_uid != os.getuid() or info.st_mode & 0o077 for info in infos):
        raise Stop("user_config_permissions")
    environment = {"HOME": home, "PATH": "/usr/bin:/bin", "LANG": "C", "NO_COLOR": "1"}
    mode = prompt("Doppler auth: existing root-scope LOGIN, or your own user TOKEN: ")
    if mode == "TOKEN":
        token = prompt("Your own Doppler user token, hidden (not a service token): ")
        environment["DOPPLER_TOKEN"] = opaque(token).decode("ascii")
    elif mode != "LOGIN":
        raise Stop("user_declined")
    return environment


class Doppler:
    def __init__(
        self, runtime: Runtime, environment: dict[str, str], runner: Runner
    ) -> None:
        self.runtime = runtime
        self.environment = environment
        self.runner = runner

    def invoke(self, command: tuple[str, ...], payload: bytes = b"") -> CommandResult:
        token = "DOPPLER_TOKEN" in self.environment
        argv = (
            self.runtime.doppler_binary,
            "--api-host", API_HOST, "--no-verify-tls=false", "--no-timeout=false",
            "--timeout", "10s", "--attempts", "1", "--no-check-version",
            "--enable-dns-resolver=false", "--debug=false", "--print-config=false", "--silent",
            "--scope", "/", "--config-dir", f"{self.environment['HOME']}/.doppler",
            "--no-read-env=false" if token else "--no-read-env",
            *command, "--project", PROJECT, "--config", CONFIG,
        )  # fmt: skip
        return self.runner(argv, payload, self.environment, COMMAND_TIMEOUT)

    def current(self) -> bytes | None:
        result = self.invoke(
            ("secrets", "get", SECRET, "--raw", "--no-exit-on-missing-secret", "--json")
        )
        category = classify(result)
        if category != "ok":
            raise Stop(category)
        if result.stderr:
            raise Stop("invalid_response")
        data = parse_object(result.stdout)
        if not data:
            return None
        value = data.get(SECRET)
        if set(data) != {SECRET} or not isinstance(value, dict):
            raise Stop("invalid_response")
        raw = opaque(value.get("raw"), "unreadable_secret")
        if raw != opaque(value.get("computed"), "unreadable_secret"):
            raise Stop("unreadable_secret")
        return raw

    def write(self, candidate: bytes) -> CommandResult:
        return self.invoke(("secrets", "set", SECRET, "--no-interactive"), candidate)


def probe_candidate(runtime: Runtime, candidate: bytes, runner: Runner) -> None:
    # -q skips ~/.curlrc; the bearer header arrives on stdin (-H @-), never argv.
    argv = (
        runtime.curl_binary, "-q", "--silent", "--show-error", "--proto", "=https",
        "--noproxy", "*", "--cacert", runtime.ca_bundle, "--max-time", "10",
        "--output", "/dev/null", "--write-out", "%{http_code}", "--header", "@-",
        runtime.bedrock_probe_url,
    )  # fmt: skip
    header = b"Authorization: Bearer " + candidate + b"\n"
    result = runner(argv, header, {"PATH": "/usr/bin:/bin", "LANG": "C"}, 20.0)
    status = result.stdout if classify(result) == "ok" else b""
    if status in (b"401", b"403"):
        raise Stop("candidate_rejected")
    if status != b"200":
        raise Stop("candidate_unverified")


@dataclass
class Report:
    commit_state: str = "confirmed_not_submitted"
    reason: str = "internal_error"
    previous_present: bool | None = None
    candidate_verified: bool = False
    write_attempted: bool = False
    write_result: str = "not_attempted"

    def output(self) -> dict[str, object]:
        return {
            "schema": "bedrock-key-admin/v2",
            "action": "upload",
            "commit_state": self.commit_state,
            "reason": self.reason,
            "project": PROJECT,
            "doppler_config": CONFIG,
            "api_host": API_HOST,
            "secret_name": SECRET,
            "previous_present": self.previous_present,
            "candidate_verified_with_bedrock": self.candidate_verified,
            "write_attempted": self.write_attempted,
            "write_result": self.write_result,
            "client_migration_verified": False,
            "may_revoke_keys": False,
            "next_step": "user_restart_clients_keep_previous_key"
            if self.commit_state in ("confirmed_committed", "already_current")
            else "stop_keep_keys",
        }


def upload(
    doppler: Doppler, runtime: Runtime, candidate: bytes, runner: Runner, report: Report
) -> None:
    current = doppler.current()
    report.previous_present = current is not None
    if current == candidate:
        report.commit_state = report.reason = "already_current"
        return
    probe_candidate(runtime, candidate, runner)
    report.candidate_verified = True
    report.write_attempted = True
    report.commit_state = "unknown"
    result = doppler.write(candidate)
    report.write_result = classify(result)
    if not result.started:
        report.commit_state = "confirmed_not_submitted"
        raise Stop(report.write_result)
    # The CLI can fail after the write landed (and succeed without it); only the
    # read-back decides.
    if doppler.current() != candidate:
        ok = report.write_result == "ok"
        raise Stop("value_mismatch" if ok else report.write_result)
    report.commit_state = "confirmed_committed"
    report.reason = "committed_and_read_back"


def administer(
    runtime: Runtime,
    *,
    runner: Runner = run_command,
    prompt: Callable[[str], str] = hidden_input,
    environ: Mapping[str, str] | None = None,
) -> Report:
    report = Report()
    try:
        environment = user_environment(
            os.environ if environ is None else environ, prompt
        )
        candidate = opaque(prompt("Complete new Bedrock API key, hidden: "))
        doppler = Doppler(runtime, environment, runner)
        upload(doppler, runtime, candidate, runner, report)
    except Stop as error:
        report.reason = error.reason
    except (KeyboardInterrupt, EOFError):
        report.reason = "cancelled"
    except Exception:  # noqa: BLE001 - Unexpected exceptions may contain secret values.
        report.reason = "internal_error"
    return report


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    report = Report(reason="invalid_arguments")
    try:
        if len(arguments) not in (1, 2) or arguments[1:] not in ([], ["upload"]):
            raise Stop("invalid_arguments")
        report = administer(load_runtime(arguments[0]))
    except Stop as error:
        report.reason = error.reason
    except KeyboardInterrupt:
        report.reason = "cancelled"
    print(json.dumps(report.output(), sort_keys=True, separators=(",", ":")))
    return 0 if report.commit_state in ("confirmed_committed", "already_current") else 2


if __name__ == "__main__":
    sys.exit(main())
