"""Fixtures for conf.d/agent-hooks/api_error_auto_continue.py, run by
tests/apps/api-error-auto-continue.bats. rex is a stub (API_ERROR_AUTO_CONTINUE_REX) that logs
its arguments and answers from a JSON spec; the Rex action itself is checked live."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

# Importing the hook must not leave __pycache__ beside it in conf.d/.
sys.dont_write_bytecode = True

HOOK = (
    Path(__file__).resolve().parents[2]
    / "conf.d"
    / "agent-hooks"
    / "api_error_auto_continue.py"
)
_spec = importlib.util.spec_from_file_location("api_error_auto_continue", HOOK)
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)

BLOCK = "block:01a20c9d-38a7-7622-b7a5-5d4aebf3999f"
STUB = r"""#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
spec = json.load(open(os.environ["STUB_SPEC"]))
ans = spec.get(sys.argv[2], {"exit": 3})
sys.stdout.write(json.dumps(ans.get("result", {})))
sys.exit(ans.get("exit", 0))
"""


class Hook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.state = self.tmp / "state"
        stub = self.tmp / "rex"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.log, self.spec_path = self.tmp / "calls.jsonl", self.tmp / "spec.json"
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", ""),
            "API_ERROR_AUTO_CONTINUE_STATE_DIR": str(self.state),
            "API_ERROR_AUTO_CONTINUE_REX": str(stub),
            "REX_BLOCK": BLOCK,
            "STUB_LOG": str(self.log),
            "STUB_SPEC": str(self.spec_path),
        }
        self.spec(
            {
                "agent_auto_continue": {
                    "result": {"action": "scheduled", "count": 1, "delay": 0}
                },
                "agent_auto_continue_send": {"result": {"action": "sent"}},
                "agent_auto_continue_reset": {"result": {"action": "reset"}},
            }
        )

    def spec(self, data):
        self.spec_path.write_text(json.dumps(data))

    def run_hook(self, mode, payload, env=None):
        r = subprocess.run(
            [sys.executable, "-IS", str(HOOK), mode],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env={**self.env, **(env or {})},
            timeout=30,
            check=False,
        )
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)

    def failure(self, error, message="", session="s1", env=None, transcript=None):
        payload = {
            "session_id": session,
            "error": error,
            "last_assistant_message": message,
        }
        if transcript:
            payload["transcript_path"] = transcript
        self.run_hook("failure", payload, env)

    def calls(self):
        return (
            [json.loads(x) for x in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )

    def actions(self, name=None):
        names = [c[1] for c in self.calls()]
        return names if name is None else [n for n in names if n == name]

    def wait_for(self, name, count=1, timeout=10):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if len(self.actions(name)) >= count:
                return True
            time.sleep(0.1)
        return False

    def rows(self):
        p = self.state / "api-error-auto-continue.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    # ---- known-good: retryable errors reach Rex ----------------------------------------------

    def test_retryable_errors_call_the_rex_action(self):
        cases = [
            ("server_error", "", "server_error"),
            ("overloaded", "", "overloaded"),
            ("unknown", "x stream disconnected before completion x", "stream_cut"),
            ("rate_limit", "API Error: Request rejected (429) slow down", "rate_limit"),
        ]
        for error, message, kind in cases:
            with self.subTest(kind):
                self.failure(error, message)
                argv = [c for c in self.calls() if c[1] == "agent_auto_continue"][-1]
                self.assertEqual(
                    argv[:5], ["do", "agent_auto_continue", "-b", BLOCK, "--json"]
                )
                self.assertIn(f"kind={kind}", argv)
        last = [c for c in self.calls() if c[1] == "agent_auto_continue"][-1]
        self.assertIn("delay=30", last)
        self.assertTrue(any(r.get("action") == "scheduled" for r in self.rows()))

    def test_a_scheduled_continue_is_sent_by_a_detached_child(self):
        self.failure("overloaded")
        self.assertTrue(self.wait_for("agent_auto_continue_send"))
        send = self.actions()[-1:]
        self.assertEqual(send, ["agent_auto_continue_send"])
        self.assertTrue(self.wait_until_row("send", "sent"))

    def wait_until_row(self, event, action, timeout=10):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if any(
                r.get("event") == event and r.get("action") == action
                for r in self.rows()
            ):
                return True
            time.sleep(0.1)
        return False

    def test_stop_resets_only_after_a_scheduled_continue(self):
        self.run_hook("stop", {"session_id": "s1"})
        self.assertEqual(self.calls(), [])
        self.failure("overloaded")
        self.run_hook("stop", {"session_id": "s1"})
        self.assertEqual(len(self.actions("agent_auto_continue_reset")), 1)
        self.run_hook("stop", {"session_id": "s1"})
        self.assertEqual(len(self.actions("agent_auto_continue_reset")), 1)

    # ---- known-bad: everything else types nothing ------------------------------------------

    def test_other_errors_never_call_rex(self):
        for error, message in (
            ("authentication_failed", ""),
            ("rate_limit", "You've hit your limit"),
            ("unknown", "some other failure"),
            ("billing_error", ""),
        ):
            self.failure(error, message)
        self.assertEqual(self.calls(), [])
        self.assertTrue(all(r["action"] == "ignore" for r in self.rows()))

    def test_outside_rex_or_non_interactive_sessions_do_nothing(self):
        self.failure("overloaded", env={"REX_BLOCK": ""})
        self.failure("overloaded", env={"REX_BLOCK": "block:$(touch x)"})
        transcript = self.tmp / "t.jsonl"
        transcript.write_text(
            json.dumps({"type": "user", "entrypoint": "sdk-cli"}) + "\n"
        )
        self.failure("overloaded", transcript=str(transcript))
        self.assertEqual(self.calls(), [])
        self.assertEqual(
            [r["action"] for r in self.rows()], ["no_rex", "no_rex", "not_interactive"]
        )
        transcript.write_text(json.dumps({"type": "user", "entrypoint": "cli"}) + "\n")
        self.failure("overloaded", transcript=str(transcript))
        self.assertEqual(len(self.actions("agent_auto_continue")), 1)

    # ---- boundary: the cap lives in Rex; a capped answer leaves no reset marker ------------

    def test_cap_reached_leaves_no_marker(self):
        self.spec(
            {"agent_auto_continue": {"result": {"action": "cap_reached", "count": 2}}}
        )
        self.failure("overloaded")
        self.run_hook("stop", {"session_id": "s1"})
        self.assertEqual([c[1] for c in self.calls()], ["agent_auto_continue"])

    def test_rate_limit_delay_from_the_message(self):
        now = datetime(2026, 12, 2, 2, 0, tzinfo=UTC)  # 10:00 at UTC+8
        msg = "API Error: Request rejected (429) not asked again before 10:05 UTC+8"
        self.assertEqual(mod.rate_limit_delay(msg, now), 302)
        self.assertEqual(
            mod.rate_limit_delay("API Error: Request rejected (429)", now), 30
        )
        self.assertEqual(mod.rate_limit_delay(msg.replace("10:05", "10:00"), now), 30)
        later = "not asked again before Dec 3 09:00 UTC+8"
        self.assertEqual(
            mod.rate_limit_delay(later, now),
            int(timedelta(hours=23).total_seconds()) + 2,
        )

    # ---- own lifecycle and failures --------------------------------------------------------

    def test_rex_failures_and_sentinel(self):
        self.spec({})
        self.failure("overloaded")
        self.assertEqual(self.rows()[-1]["rex"], "exit 3")
        self.failure(
            "overloaded",
            env={
                "API_ERROR_AUTO_CONTINUE_REX": str(self.tmp / "none"),
                "PATH": "/nonexistent",
            },
        )
        self.state.mkdir(exist_ok=True)
        (self.state / "api-error-auto-continue.disabled").write_text("")
        self.failure("overloaded")
        self.assertEqual(len(self.actions("agent_auto_continue")), 1)

    def test_linked_log_is_refused(self):
        victim = self.tmp / "victim"
        victim.write_text("keep")
        self.state.mkdir()
        (self.state / "api-error-auto-continue.jsonl").symlink_to(victim)
        self.failure("overloaded")
        self.assertEqual(victim.read_text(), "keep")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
