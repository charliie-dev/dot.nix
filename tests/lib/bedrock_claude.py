"""Synthetic-only Claude launcher contracts; no native client or credential reads."""

import importlib.util
import io
import json
import os
import plistlib
import pty
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

SOURCE = Path(__file__).resolve().parents[2] / "conf.d/bedrock-api-key/claude.py"
PYTHON = str(Path(sys.executable).resolve())
FAKE_KEY = "synthetic-bedrock-key-never-a-real-secret"
CANARY = "synthetic-secret-must-not-appear-in-errors"


def load_module(name: str = "bedrock_claude_launcher") -> Any:
    spec = importlib.util.spec_from_file_location(name, SOURCE)
    if spec is None or spec.loader is None:
        raise RuntimeError("launcher source fixture is missing")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sys.dont_write_bytecode = True
L = load_module()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def executable(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{PYTHON}\n{body}\n", encoding="utf-8")
    path.chmod(0o700)


def gone(pid: int) -> bool:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


class Fixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(
            prefix="bedrock-claude-", dir=os.environ.get("TMPDIR")
        )
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.store = self.root / "store"
        self.bin = self.root / "bin"
        self.cwd = self.root / "work"
        self.managed = self.root / "system/ClaudeCode"
        self.preferences = self.root / "system/Managed Preferences"
        for directory in (self.home, self.store, self.bin, self.cwd):
            directory.mkdir(parents=True)
        self.claude_home = self.home / "config/claude"
        self.script = self.store / "claude.py"
        self.script.write_bytes(SOURCE.read_bytes())
        interpreter = self.store / "python3"
        interpreter.write_text(f'#!/bin/sh\nexec {shlex.quote(PYTHON)} "$@"\n')
        interpreter.chmod(0o700)
        self.runtime: dict[str, Any] = {
            "claude_home": str(self.claude_home),
            "doppler_run": str(self.store / "doppler-run"),
            "python": str(interpreter),
            "claude_binary": "claude",
            "claude_overlay": str(self.store / "overlay.json"),
            "process_control": str(self.store / "process_control.py"),
            "claude_env": {
                "CLAUDE_CODE_USE_BEDROCK": "1",
                "AWS_REGION": "ap-northeast-1",
                "AWS_CONFIG_FILE": str(self.store / "aws-config"),
                "AWS_PROFILE": "",
                "ANTHROPIC_API_KEY": "",
                **{
                    f"ANTHROPIC_DEFAULT_{k}_MODEL": ""
                    for k in ("FABLE", "OPUS", "SONNET", "HAIKU")
                },
            },
        }
        Path(self.runtime["process_control"]).write_bytes(
            (SOURCE.parent / "process_control.py").read_bytes()
        )
        self.runtime_path = self.store / "runtime.json"
        write_json(self.runtime_path, self.runtime)
        write_json(Path(self.runtime["claude_overlay"]), {"env": {}})
        self.runner_log = self.root / "runner.json"
        self.ready = self.root / "ready.json"
        self.env = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "TMPDIR": str(self.root),
            "LANG": "C",
            "TERM": "xterm-256color",
            "USER": "fixture",
            "LOGNAME": "fixture",
        }
        self.client = self.bin / "claude"
        executable(
            self.client,
            "import json, os, sys\nprint(json.dumps({'argv': sys.argv[1:], 'env': dict(os.environ)}))",
        )
        self.write_runner()
        self.enterContext(mock.patch.object(L, "SCRIPT_PATH", self.script))
        self.enterContext(mock.patch.object(L, "MANAGED_DIR", self.managed))
        self.enterContext(mock.patch.object(L, "MANAGED_PREFERENCES", self.preferences))
        self.enterContext(
            mock.patch.object(L, "account", return_value=("fixture", self.home))
        )
        self.enterContext(mock.patch.dict(os.environ, self.env, clear=True))

    def write_runner(self, body: str | None = None) -> None:
        default = f"env = dict(os.environ)\nenv[{L.KEY_NAME!r}] = {FAKE_KEY!r}\nenv['DOPPLER_CONFIG_DIR'] = '/synthetic/isolated'\nos.execve(sys.argv[3], sys.argv[3:], env)"
        prefix = (
            "import json, os, signal, subprocess, sys, time\nfrom pathlib import Path\n"
            f"Path({str(self.runner_log)!r}).write_text(json.dumps({{'argv': sys.argv[1:], 'env': dict(os.environ)}}))\n"
            "if sys.argv[1:3] != ['bedrock-claude', '--']:\n    raise SystemExit(92)\n"
        )
        executable(
            Path(self.runtime["doppler_run"]),
            prefix + (default if body is None else body),
        )

    def prepare(self, arguments: list[str] | None = None):
        return L.preflight(self.runtime, arguments or [], dict(os.environ))

    def reject(self, code: str, function: Any, *args: Any) -> None:
        with self.assertRaises(L.LaunchError) as raised:
            function(*args)
        self.assertEqual(raised.exception.code, code)

    def run_main(self, args: list[str] | None = None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            redirect_stdout(stdout),
            redirect_stderr(stderr),
            mock.patch.object(L.os, "execve") as execute,
        ):
            status = L.main([str(self.runtime_path), *(args or [])])
        return status, stdout.getvalue(), stderr.getvalue(), execute

    def driver(self, args: list[str] | None = None) -> list[str]:
        code = (
            "import importlib.util, sys\nfrom pathlib import Path\n"
            f"s=importlib.util.spec_from_file_location('fixture_launcher', {str(self.script)!r})\n"
            "m=importlib.util.module_from_spec(s); sys.modules[s.name]=m; s.loader.exec_module(m)\n"
            f"m.MANAGED_DIR=Path({str(self.managed)!r}); m.MANAGED_PREFERENCES=Path({str(self.preferences)!r})\n"
            f"m.account=lambda: ('fixture', Path({str(self.home)!r}))\n"
            "sys.exit(m.main(sys.argv[1:]))\n"
        )
        return [PYTHON, "-I", "-c", code, str(self.runtime_path), *(args or [])]

    def run_driver(self, args: list[str] | None = None):
        return subprocess.run(
            self.driver(args),
            cwd=self.cwd,
            env=self.env,
            capture_output=True,
            timeout=8,
            check=False,
        )


class Runtime(Fixture):
    def test_runtime_defaults_binary_and_accepts_nix_fields(self):
        self.runtime.pop("claude_binary")
        write_json(self.runtime_path, self.runtime)
        loaded = L.load_runtime(str(self.runtime_path))
        self.assertEqual(loaded["claude_binary"], "claude")

    def test_runtime_rejects_missing_or_drifted_fields(self):
        cases = [
            {"claude_env": None},
            {"claude_env": {"AWS_REGION": "ap-northeast-1", L.KEY_NAME: ""}},
            {"claude_env": {"CLAUDE_CODE_USE_BEDROCK": "1"}},
            {"process_control": "relative.py"},
            {"claude_overlay": None},
        ]
        for change in cases:
            with self.subTest(change=list(change)):
                write_json(self.runtime_path, self.runtime | change)
                self.reject("runtime", L.load_runtime, str(self.runtime_path))
        self.reject("runtime", L.load_runtime, str(self.root / "absent.json"))

    def test_runtime_errors_reach_main_without_bootstrap(self):
        write_json(self.runtime_path, self.runtime | {"claude_env": {}})
        status, stdout, stderr, execute = self.run_main()
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("runtime", stderr)
        execute.assert_not_called()
        self.assertFalse(self.runner_log.exists())


class ManagedSettings(Fixture):
    def managed_json(self, value: Any, name: str = "managed-settings.json") -> Path:
        path = self.managed / name
        write_json(path, value)
        return path

    def test_absent_and_inert_managed_sources_pass(self):
        self.assertEqual(self.prepare().report["managed_sources"], [])
        self.managed_json({"permissions": {"deny": ["WebFetch"]}, "env": {}})
        self.assertEqual(
            self.prepare().report["managed_sources"], ["managed-settings.json"]
        )

    def test_env_url_proxy_and_helpers_stop_in_every_managed_location(self):
        values = [
            {"env": {"HTTPS_PROXY": "http://gateway.invalid"}},
            {"env": {"ANTHROPIC_BEDROCK_BASE_URL": ""}},
            {"forceLoginGatewayUrl": "https://gateway.invalid"},
            {"httpProxy": "http://gateway.invalid"},
            {"apiKeyHelper": ""},
            {"awsCredentialExport": CANARY},
        ]
        locations = [
            lambda value: self.managed_json(value),
            lambda value: self.managed_json(value, "managed-settings.d/20-mdm.json"),
            lambda value: self.plist(value, self.preferences / "fixture"),
            lambda value: self.plist(value, self.preferences, binary=True),
        ]
        for location in locations:
            for value in values:
                with self.subTest(value=value):
                    path = location(value)
                    status, _stdout, stderr, execute = self.run_main()
                    self.assertEqual(status, 1)
                    self.assertIn("managed-settings", stderr)
                    self.assertNotIn(CANARY, stderr)
                    execute.assert_not_called()
                    self.assertFalse(self.runner_log.exists())
                    path.unlink()

    def plist(self, value: Any, directory: Path, binary: bool = False) -> Path:
        path = directory / L.MANAGED_PLIST
        path.parent.mkdir(parents=True, exist_ok=True)
        fmt = plistlib.FMT_BINARY if binary else plistlib.FMT_XML
        path.write_bytes(plistlib.dumps(value, fmt=fmt))
        return path

    def test_hidden_and_non_json_dropins_are_not_loaded(self):
        self.managed_json({"apiKeyHelper": CANARY}, "managed-settings.d/.hidden.json")
        (self.managed / "managed-settings.d/ignored.txt").write_text(CANARY)
        self.assertEqual(self.prepare().report["status"], "ok")

    def test_malformed_unreadable_and_nonregular_sources_fail_closed(self):
        path = self.managed / "managed-settings.json"
        path.parent.mkdir(parents=True)
        for raw in (b'{"env":{},"env":{}}', b"[]", b"{", b'{"x":NaN}'):
            path.write_bytes(raw)
            self.reject("settings-format", self.prepare)
        path.unlink()
        os.mkfifo(path)
        self.reject("settings-unreadable", self.prepare)
        path.unlink()
        path.symlink_to(self.root / "missing")
        self.reject("settings-unreadable", self.prepare)

    def test_user_and_project_settings_are_left_to_the_overlay(self):
        for path in (
            self.claude_home / "settings.json",
            self.cwd / ".claude/settings.local.json",
        ):
            write_json(path, {"apiKeyHelper": CANARY, "env": {L.KEY_NAME: ""}})
        result = self.run_driver()
        self.assertEqual(result.returncode, 0, result.stderr)


class EnvironmentAndArguments(Fixture):
    def test_ambient_credentials_endpoints_and_doppler_overrides_are_removed(self):
        dirty = {
            L.KEY_NAME: CANARY,
            "AWS_ACCESS_KEY_ID": CANARY,
            "AWS_PROFILE": CANARY,
            "AWS_ENDPOINT_URL_BEDROCK": CANARY,
            "DOPPLER_TOKEN": CANARY,
            "GROK_AUTH_PROVIDER_TOKEN": CANARY,
            "ANTHROPIC_SMALL_FAST_MODEL": CANARY,
            "GOOGLE_APPLICATION_CREDENTIALS": CANARY,
            "AZURE_OPENAI_API_KEY": CANARY,
            "PYTHONPATH": CANARY,
            "BASH_ENV": CANARY,
            "DO_NOT_TRACK": "1",
            "CLAUDE_CONFIG_DIR": CANARY,
            "HTTPS_PROXY": "https://proxy.example.invalid",
        }
        with mock.patch.dict(os.environ, dirty):
            clean = self.prepare().environment
        self.assertNotIn(CANARY, json.dumps(clean))
        self.assertNotIn(L.KEY_NAME, clean)
        self.assertEqual(clean["DO_NOT_TRACK"], "1")
        self.assertEqual(clean["HTTPS_PROXY"], dirty["HTTPS_PROXY"])
        self.assertEqual(clean["CLAUDE_CONFIG_DIR"], str(self.claude_home))
        self.assertEqual(clean["AWS_PROFILE"], "")
        for key, value in self.runtime["claude_env"].items():
            self.assertEqual(clean[key], value)

    def test_ambient_host_helper_and_skip_auth_presence_stop(self):
        for key, code in (
            ("CLAUDE_CODE_SKIP_BEDROCK_AUTH", "skip-auth"),
            ("CLAUDE_CODE_HOST_CREDS_FILE", "host-source"),
            ("CLAUDE_CODE_CLIENT_DATA_URL", "host-source"),
            ("awsAuthRefresh", "auth-helper"),
        ):
            self.reject(code, L.validate_ambient, {key: ""})

    def test_service_tier_is_preserved_or_rejected(self):
        key = L.SERVICE_TIER_KEY
        for tier in ("", "default", "priority", "flex", "reserved"):
            with mock.patch.dict(os.environ, {key: tier}):
                self.assertEqual(self.prepare().environment[key], tier)
        for value in ("standard", " flex ", CANARY):
            with mock.patch.dict(os.environ, {key: value}):
                self.reject("service-tier", self.prepare)

    def test_config_flags_stop_in_both_forms_but_not_after_delimiter(self):
        for flag in L.CONFIG_FLAGS:
            self.reject("arguments", L.validate_arguments, [flag, CANARY])
            self.reject("arguments", L.validate_arguments, [flag + "=" + CANARY])
        self.assertEqual(
            L.validate_arguments(["--", "--settings=" + CANARY]),
            ("opus", ["sonnet"]),
        )

    def test_model_aliases_ids_and_fallback(self):
        self.assertEqual(L.validate_arguments([]), ("opus", ["sonnet"]))
        for model in (
            "fable",
            "fable[1m]",
            "opus",
            "opus[1m]",
            "sonnet",
            "haiku",
            "global.anthropic.claude-haiku-9-9",
            "global.anthropic.claude-fable-9-9",
            "global.anthropic.claude-haiku-9-9-20990101-v1:0",
        ):
            self.assertEqual(
                L.validate_arguments(["--model", model, "--fallback-model=sonnet"]),
                (model, ["sonnet"]),
            )
        sonnet = "global.anthropic.claude-sonnet-9-9"
        self.assertEqual(
            L.validate_arguments(["--fallback-model", sonnet]), ("opus", [sonnet])
        )
        for args in (
            ["--model"],
            ["--model=" + CANARY],
            ["--model=haiku", "--model=sonnet"],
            ["--fallback-model=haiku"],
            ["--fallback-model=global.anthropic.claude-opus-9-9"],
            ["--fallback-model=global.anthropic.claude-sonnet-9-9,haiku"],
            ["--model=global.anthropic.claude-gemini-9-9"],
            ["--model=us.anthropic.claude-opus-9-9"],
            ["--model=anthropic.claude-opus-9-9"],
            ["--model=global.anthropic.claude-opus-9-9 "],
            ["--model=global.anthropic.claude-opus-9 9"],
            ["--model=global.anthropic.claude-opus-9-9/x"],
            ["--model=global.anthropic.claude-opus-9-9\n"],
            ["--model=global.anthropic.claude-opus-"],
            ["--model=global.anthropic.claude-opus-9-9:x"],
            ["--model=global.anthropic.claude-opus-9-9,haiku"],
            ["--model=arn:aws:bedrock:::global.anthropic.claude-opus-9-9"],
        ):
            self.reject("arguments", L.validate_arguments, args)

    def test_invalid_arguments_stop_before_settings_or_bootstrap(self):
        with mock.patch.object(L, "check_managed", side_effect=AssertionError):
            self.reject("arguments", self.prepare, ["--settings=" + CANARY])
        self.assertFalse(self.runner_log.exists())


class BootstrapAndLaunch(Fixture):
    def test_fixed_emitter_pipe_and_final_exec(self):
        args = ["--model=fable", "-p", "quoted 'prompt'\nwith newline"]
        result = self.run_driver(args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        client = json.loads(result.stdout)
        runner = json.loads(self.runner_log.read_text())
        self.assertEqual(
            runner["argv"],
            [
                "bedrock-claude",
                "--",
                self.runtime["python"],
                "-I",
                str(self.script),
                "--internal-emit",
            ],
        )
        self.assertNotIn(L.KEY_NAME, runner["env"])
        self.assertEqual(client["env"][L.KEY_NAME], FAKE_KEY)
        self.assertNotIn("DOPPLER_CONFIG_DIR", client["env"])
        self.assertEqual(
            client["argv"], ["--settings", self.runtime["claude_overlay"], *args]
        )
        self.assertNotIn(FAKE_KEY, json.dumps(client["argv"]))

    def test_fresh_key_replaces_ambient_snapshot(self):
        self.env[L.KEY_NAME] = CANARY
        self.env["DOPPLER_API_HOST"] = "https://wrong.example.invalid"
        result = self.run_driver()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["env"][L.KEY_NAME], FAKE_KEY)
        self.assertNotIn(CANARY, self.runner_log.read_text())
        self.assertNotIn("DOPPLER_API_HOST", self.runner_log.read_text())

    def test_interactive_tty_and_outer_pid_survive(self):
        executable(
            self.client,
            f"import json, os\nprint(json.dumps({{'tty': os.isatty(0) and os.isatty(1), 'pid': os.getpid(), 'key': {L.KEY_NAME!r} in os.environ}}))",
        )
        master, slave = pty.openpty()
        process = subprocess.Popen(
            self.driver(), cwd=self.cwd, env=self.env, stdin=slave, stdout=slave,
            stderr=subprocess.PIPE,
        )  # fmt: skip
        try:
            _stdout, stderr = process.communicate(timeout=8)
            self.assertEqual(process.returncode, 0, stderr)
            response = json.loads(os.read(master, 65536))
        finally:
            os.close(slave)
            os.close(master)
        self.assertEqual(response, {"tty": True, "pid": process.pid, "key": True})

    def test_key_format_is_bounded_printable_and_not_an_envelope(self):
        for value in (
            "",
            " ",
            "key\n",
            "非ascii",
            '{"access_token":"SYNTHETIC_ONLY"}',
            '["SYNTHETIC_ONLY"]',
            '"SYNTHETIC_ONLY"',
            "a" * (L.MAX_KEY_BYTES + 1),
        ):
            self.reject("invalid-key", L.validate_key, value)
        self.assertEqual(L.validate_key("a" * L.MAX_KEY_BYTES), "a" * L.MAX_KEY_BYTES)

    def test_emitter_is_bare_and_rejects_extra_environment(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            L.emit_key({L.KEY_NAME: FAKE_KEY, "PYTHONNOUSERSITE": "true"})
        self.assertEqual(stdout.getvalue(), FAKE_KEY)
        self.reject("invalid-key", L.emit_key, {})
        for key, value in (
            ("DOPPLER_TOKEN", ""),
            ("DOPPLER_PROJECT", ""),
            ("UNEXPECTED_MANAGED_SECRET", ""),
            ("PYTHONNOUSERSITE", CANARY),
        ):
            self.reject(
                "emitter-boundary", L.emit_key, {L.KEY_NAME: FAKE_KEY, key: value}
            )

    def test_internal_invocation_cannot_select_runtime_or_command(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = L.main(["--internal-emit", str(self.runtime_path), "azure", "--"])
        self.assertEqual((status, stdout.getvalue()), (1, ""))
        self.assertIn("arguments", stderr.getvalue())

    def test_bootstrap_failure_and_stderr_are_not_forwarded(self):
        for body, code in (
            (f"print({CANARY!r})\nprint({CANARY!r}, file=sys.stderr)\nraise SystemExit(7)", "bootstrap-failed"),
            (f"sys.stdout.write({FAKE_KEY!r})\nsys.stderr.write({CANARY!r})", "bootstrap-output"),
            (f"sys.stdout.write('x' * {L.MAX_KEY_BYTES + 8192})", "bootstrap-output"),
            (f"env = dict(os.environ)\nenv.update({{{L.KEY_NAME!r}: {FAKE_KEY!r}, 'DOPPLER_PROJECT': {CANARY!r}}})\nos.execve(sys.argv[3], sys.argv[3:], env)", "bootstrap-failed"),
        ):  # fmt: skip
            with self.subTest(code=code):
                self.write_runner(body)
                status, stdout, stderr, execute = self.run_main()
                self.assertEqual((status, stdout), (1, ""))
                self.assertIn(code, stderr)
                self.assertNotIn(CANARY, stderr)
                self.assertNotIn(FAKE_KEY, stderr)
                execute.assert_not_called()

    def test_timeout_kills_the_bootstrap_process_group(self):
        self.write_runner(
            f"child = subprocess.Popen([{PYTHON!r}, '-I', '-c', 'import time; time.sleep(60)'], env={{{L.KEY_NAME!r}: {FAKE_KEY!r}}})\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            f"Path({str(self.ready)!r}).write_text(json.dumps([os.getpid(), child.pid]))\ntime.sleep(60)"
        )
        with mock.patch.object(L, "BOOTSTRAP_TIMEOUT", 1):
            status, stdout, stderr, execute = self.run_main()
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("bootstrap-timeout", stderr)
        execute.assert_not_called()
        self.assertTrue(all(gone(pid) for pid in json.loads(self.ready.read_text())))

    def test_cancellation_kills_the_bootstrap_group_and_exits_130(self):
        self.write_runner(
            f"child = subprocess.Popen([{PYTHON!r}, '-I', '-c', 'import time; time.sleep(60)'])\n"
            f"Path({str(self.ready)!r}).write_text(json.dumps([os.getpid(), child.pid]))\ntime.sleep(60)"
        )
        process = subprocess.Popen(
            self.driver(), cwd=self.cwd, env=self.env, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )  # fmt: skip
        deadline = time.monotonic() + 8
        while not self.ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        pids = json.loads(self.ready.read_text())
        process.send_signal(signal.SIGTERM)
        stdout, stderr = process.communicate(timeout=8)
        self.assertEqual((process.returncode, stdout), (130, b""), stderr)
        self.assertIn(b"cancelled", stderr)
        self.assertTrue(all(gone(pid) for pid in pids))

    def test_start_exec_and_unexpected_failures_are_classified(self):
        runtime = self.runtime | {"doppler_run": str(self.store / "absent-runner")}
        self.reject("bootstrap-start", L.read_key, runtime, self.env)
        with mock.patch.object(L.os, "execve", side_effect=OSError(CANARY)):
            self.reject("client-exec", L.launch, self.runtime, [], self.env)
        with mock.patch.object(L, "load_runtime", side_effect=RuntimeError(CANARY)):
            status, stdout, stderr, _execute = self.run_main()
        self.assertEqual((status, stdout), (1, ""))
        self.assertIn("unexpected", stderr)
        self.assertNotIn(CANARY, stderr)

    def test_missing_or_nonexecutable_client_stops_before_bootstrap(self):
        self.client.chmod(0o600)
        status, _stdout, stderr, execute = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn("unsupported-client", stderr)
        execute.assert_not_called()
        self.assertFalse(self.runner_log.exists())

    def test_preflight_only_does_not_request_key(self):
        status, stdout, stderr, execute = self.run_main(["--bedrock-preflight"])
        self.assertEqual((status, stderr), (0, ""))
        report = json.loads(stdout)
        self.assertNotIn("model_pins", report)
        self.assertEqual(report["region"], "ap-northeast-1")
        self.assertFalse(self.runner_log.exists())
        execute.assert_not_called()

    def test_import_does_not_read_settings_execute_or_emit(self):
        stdout = io.StringIO()
        with (
            mock.patch.object(Path, "open", side_effect=AssertionError),
            mock.patch.object(L.os, "open", side_effect=AssertionError),
            mock.patch.object(subprocess, "Popen", side_effect=AssertionError),
            redirect_stdout(stdout),
        ):
            module = load_module("bedrock_import_fixture")
        self.assertTrue(callable(module.main))
        self.assertEqual(stdout.getvalue(), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
