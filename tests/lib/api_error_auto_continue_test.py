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
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock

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

# A random block id: a real pane's id would let any call that reached the real rex type into it.
BLOCK = f"block:{uuid.uuid4()}"
PID = 4242
STUB = r"""#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
spec = json.load(open(os.environ["STUB_SPEC"]))
ans = spec.get(sys.argv[2], {"exit": 3})
with open(os.environ["STUB_ANSWERS"], "a") as f:
    f.write(json.dumps([sys.argv[2], ans.get("result", {}).get("action")]) + "\n")
sys.stdout.write(json.dumps(ans.get("result", {})))
sys.exit(ans.get("exit", 0))
"""


class Hook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        # Cleanups run last-in first-out: wait for the detached senders before the directory goes.
        self.addCleanup(self.wait_for_senders)
        self.state = self.tmp / "state"
        stub = self.tmp / "rex"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.log, self.spec_path = self.tmp / "calls.jsonl", self.tmp / "spec.json"
        self.answers = self.tmp / "answers.jsonl"
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.tmp),
            "API_ERROR_AUTO_CONTINUE_STATE_DIR": str(self.state),
            "API_ERROR_AUTO_CONTINUE_REX": str(stub),
            "REX_BLOCK": BLOCK,
            "STUB_LOG": str(self.log),
            "STUB_SPEC": str(self.spec_path),
            "STUB_ANSWERS": str(self.answers),
        }
        self.spec(
            {
                "agent_auto_continue": {
                    "result": {
                        "action": "scheduled",
                        "count": 1,
                        "delay": 0,
                        "pid": PID,
                    }
                },
                "agent_auto_continue_send": {"result": {"action": "sent"}},
                "agent_auto_continue_reset": {"result": {"action": "reset"}},
            }
        )

    def spec(self, data):
        self.spec_path.write_text(json.dumps(data))

    def wait_for_senders(self, timeout=10):
        """Every scheduled continue spawns one detached sender; each must have logged its end."""
        end = time.monotonic() + timeout
        while True:
            rows = self.rows()
            scheduled = sum(
                1
                for r in rows
                if r.get("event") == "failure" and r.get("action") == "scheduled"
            )
            done = sum(1 for r in rows if r.get("event") == "send")
            if done >= scheduled:
                return
            if time.monotonic() > end:
                self.fail(f"{scheduled - done} detached sender(s) still running")
            time.sleep(0.1)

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
        if p.is_symlink() or not p.exists():
            return []
        return [json.loads(x) for x in p.read_text().splitlines()]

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

    # ---- ported from upstream bdd1135: a relay's mid-stream overload arrives as error=unknown ----

    def test_transient_overload_markers_reach_rex(self):
        samples = (
            "API Error: This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
            'API Error: Google Gemini: 503 Service Unavailable: [{ "error": { "code": 503, "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.", "status": "UNAVAILABLE" } } ]',
            "API Error: Our servers are currently overloaded. Please try again later.",
        )
        for idx, message in enumerate(samples, 1):
            with self.subTest(message=message[:60]):
                self.failure("unknown", message, session=f"overload-{idx}")
                argv = [c for c in self.calls() if c[1] == "agent_auto_continue"][-1]
                self.assertIn("kind=transient_overload", argv)
                # The overload wait lives in init.lua (overload_delay), not in a delay= pair.
                self.assertFalse(any(a.startswith("delay=") for a in argv))
        self.assertEqual(len(self.actions("agent_auto_continue")), len(samples))

    def test_transient_overload_rejects_generic_or_non_api_error_or_other_types(self):
        high_demand = "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later."
        for error, message in (
            ("unknown", "API Error: Please try again later."),
            ("unknown", f"Discussing {high_demand} in normal assistant prose."),
            ("invalid_request", f"API Error: {high_demand}"),
            ("rate_limit", f"API Error: {high_demand}"),
            (
                "rate_limit",
                "You've hit your weekly limit · resets Nov 26 at 3am (Asia/Taipei)",
            ),
        ):
            self.failure(error, message)
        self.assertEqual(self.calls(), [])
        self.assertEqual([r["action"] for r in self.rows()], ["ignore"] * 5)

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

    # ---- boundary: the cap lives in Rex and counts per session; a capped session still resets --

    def test_cap_reached_leaves_a_marker_so_stop_resets_the_session(self):
        self.spec(
            {
                "agent_auto_continue": {
                    "result": {"action": "cap_reached", "count": 2}
                },
                "agent_auto_continue_reset": {"result": {"action": "reset"}},
            }
        )
        self.failure("overloaded")
        self.run_hook("stop", {"session_id": "s1"})
        self.assertEqual(
            [c[1] for c in self.calls()],
            ["agent_auto_continue", "agent_auto_continue_reset"],
        )
        self.assertIn("session=s1", self.calls()[-1])

    def test_schedule_and_reset_carry_the_session_id(self):
        self.failure("overloaded", session="sess-a")
        self.run_hook("stop", {"session_id": "sess-a"})
        schedule, reset = (
            self.calls()[0],
            next(c for c in self.calls() if c[1] == "agent_auto_continue_reset"),
        )
        self.assertIn("session=sess-a", schedule)
        self.assertIn("session=sess-a", reset)

    # ---- A: a pending send is cancelled and carries the agent's pid ------------------------

    def schedule_result(self, delay=1, pid=PID):
        result = {"action": "scheduled", "count": 1, "delay": delay}
        if pid is not None:
            result["pid"] = pid
        self.spec(
            {
                "agent_auto_continue": {"result": result},
                "agent_auto_continue_send": {"result": {"action": "sent"}},
                "agent_auto_continue_reset": {"result": {"action": "reset"}},
            }
        )

    def test_send_carries_the_pid_rex_recorded(self):
        self.failure("overloaded")
        self.assertTrue(self.wait_for("agent_auto_continue_send"))
        send = next(c for c in self.calls() if c[1] == "agent_auto_continue_send")
        self.assertIn(f"pid={PID}", send)

    def schedule_in_process(self, session="s1"):
        """Run the failure hook here and capture the detached sender's argv instead of starting
        it, so a cancel test controls when the send happens instead of racing a timer."""
        senders, real = [], subprocess.Popen

        def popen(argv, *args, **kwargs):
            if "--send" in argv:
                senders.append(argv[argv.index("--send") + 1 :])
                return mock.Mock()
            return real(argv, *args, **kwargs)

        with (
            mock.patch.dict(os.environ, self.env, clear=True),
            mock.patch.object(mod.subprocess, "Popen", popen),
        ):
            mod.on_failure(
                {
                    "session_id": session,
                    "error": "overloaded",
                    "last_assistant_message": "",
                }
            )
        [sender] = senders
        return sender

    def send_in_process(self, sender):
        block, _delay, session, token, pid = sender
        with mock.patch.dict(os.environ, self.env, clear=True):
            mod.send_later(block, "0", session, token, pid)

    def test_a_turn_end_or_session_end_cancels_a_pending_send(self):
        for mode in ("stop", "end"):
            with self.subTest(mode=mode):
                session = f"cancel-{mode}"
                sender = self.schedule_in_process(session)
                self.run_hook(mode, {"session_id": session})
                self.send_in_process(sender)
                self.assertEqual(self.actions("agent_auto_continue_send"), [])
                self.assertEqual(
                    [
                        r["action"]
                        for r in self.rows()
                        if r.get("event") == "send" and r["session"] == session
                    ],
                    ["cancelled"],
                )
        self.assertEqual(len(self.actions("agent_auto_continue_reset")), 2)

    def test_the_users_own_prompt_cancels_a_pending_send_but_stop_still_resets(self):
        sender = self.schedule_in_process()
        self.run_hook("prompt", {"session_id": "s1", "prompt": "keep going"})
        self.send_in_process(sender)
        self.assertEqual(self.actions("agent_auto_continue_send"), [])
        self.assertEqual(
            [r["action"] for r in self.rows() if r.get("event") == "send"],
            ["cancelled"],
        )
        self.run_hook("stop", {"session_id": "s1"})
        self.assertEqual(len(self.actions("agent_auto_continue_reset")), 1)

    def test_a_later_failure_supersedes_the_earlier_pending_send(self):
        first = self.schedule_in_process()
        second = self.schedule_in_process()
        self.send_in_process(first)
        self.send_in_process(second)
        self.assertEqual(len(self.actions("agent_auto_continue_send")), 1)
        self.assertEqual(
            [r["action"] for r in self.rows() if r.get("event") == "send"],
            ["cancelled", "sent"],
        )

    def test_a_schedule_without_a_pid_sends_nothing_but_still_resets(self):
        self.schedule_result(delay=0, pid=None)
        self.failure("overloaded")
        self.assertEqual(self.rows()[-1]["action"], "no_owner")
        self.run_hook("stop", {"session_id": "s1"})
        self.assertEqual(
            self.actions(), ["agent_auto_continue", "agent_auto_continue_reset"]
        )

    def test_a_planted_marker_link_is_not_followed(self):
        victim = self.tmp / "victim"
        victim.write_text("keep")
        (self.state / "api-error-auto-continue").mkdir(parents=True)
        (self.state / "api-error-auto-continue" / "s1").symlink_to(victim)
        self.failure("overloaded")
        self.assertEqual(victim.read_text(), "keep")
        self.assertTrue(self.wait_for("agent_auto_continue_send"))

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
        self.assertEqual(self.rows()[-1]["rex"], "missing")
        self.state.mkdir(exist_ok=True)
        (self.state / "api-error-auto-continue.disabled").write_text("")
        self.failure("overloaded")
        self.assertEqual(len(self.actions("agent_auto_continue")), 1)

    def test_missing_override_never_falls_back_to_another_rex(self):
        # A rex on PATH and one at the app path stand in for the real binary; neither may run.
        decoy_log = self.tmp / "decoy.log"
        decoy = f"#!/bin/sh\necho called >> {decoy_log}\n"
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        app = self.tmp / mod.REX_APP.removeprefix("~/")
        app.parent.mkdir(parents=True)
        for path in (bin_dir / "rex", app):
            path.write_text(decoy)
            path.chmod(0o755)
        self.failure(
            "overloaded",
            env={
                "API_ERROR_AUTO_CONTINUE_REX": str(self.tmp / "none"),
                "PATH": f"{bin_dir}:/usr/bin:/bin",
            },
        )
        self.assertEqual(self.rows()[-1]["rex"], "missing")
        self.assertFalse(decoy_log.exists())

    def test_linked_log_is_refused(self):
        victim = self.tmp / "victim"
        victim.write_text("keep")
        self.state.mkdir()
        (self.state / "api-error-auto-continue.jsonl").symlink_to(victim)
        self.failure("overloaded")
        self.assertEqual(victim.read_text(), "keep")
        # The linked log hides the sender's end from wait_for_senders; wait for its call instead.
        self.assertTrue(self.wait_for("agent_auto_continue_send"))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
