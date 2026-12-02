"""Fixtures for conf.d/agent-hooks/session_limit_nudge.py and model_drift_watch.py,
run by tests/apps/usage-nudges.bats."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[2] / "conf.d" / "agent-hooks"


class Base(unittest.TestCase):
    script = ""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.state = self.tmp / "state"
        self.cache = self.tmp / "rate-limits.json"
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", ""),
            "SESSION_LIMIT_NUDGE_STATE_DIR": str(self.state),
            "SESSION_LIMIT_NUDGE_CACHE": str(self.cache),
            "MODEL_DRIFT_STATE_DIR": str(self.state),
        }

    def run_hook(self, payload, env=None):
        r = subprocess.run(
            [sys.executable, "-IS", str(HOOKS / self.script)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env={**self.env, **(env or {})},
            timeout=20,
            check=False,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None


class SessionLimit(Base):
    script = "session_limit_nudge.py"

    def write_cache(self, used, resets="1796200000", age=0):
        self.cache.write_text(
            json.dumps(
                {
                    "five_hour": {"used_percentage": used, "resets_at": resets},
                    "seven_day": {"used_percentage": 10},
                    "updated_at": int(time.time()) - age,
                }
            )
        )

    def hook(self, session="s1", **kw):
        return self.run_hook(
            {"session_id": session, "tool_name": "Bash", **kw.pop("extra", {})}, **kw
        )

    def test_quiet_without_fresh_data_or_below_threshold(self):
        self.assertIsNone(self.hook())
        self.write_cache(95, age=901)
        self.assertIsNone(self.hook())
        self.write_cache(89.9)
        self.assertIsNone(self.hook())
        self.cache.write_text("not json")
        self.assertIsNone(self.hook())

    def test_nudges_once_per_window_and_session(self):
        self.write_cache(90)
        out = self.hook()
        self.assertIn("90%", out["systemMessage"])
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PostToolUse")
        self.assertNotIn("90", out["hookSpecificOutput"]["additionalContext"])
        self.assertIsNone(self.hook())
        self.assertIsNotNone(self.hook(session="s2"))
        self.write_cache(97, resets="1796218000")
        self.assertIsNotNone(self.hook())

    def test_subagents_threshold_override_and_sentinel(self):
        self.write_cache(50)
        self.assertIsNone(self.hook())
        self.assertIsNotNone(self.hook(env={"SESSION_LIMIT_NUDGE_THRESHOLD": "40"}))
        self.write_cache(99, resets="1")
        self.assertIsNone(self.hook(session="sub", extra={"agent_id": "a1"}))
        self.state.mkdir(exist_ok=True)
        (self.state / "session-limit-nudge.disabled").write_text("")
        self.assertIsNone(self.hook(session="s9"))

    def test_linked_cache_is_ignored(self):
        real = self.tmp / "real.json"
        real.write_text(
            json.dumps(
                {
                    "five_hour": {"used_percentage": 99, "resets_at": "1"},
                    "updated_at": int(time.time()),
                }
            )
        )
        self.cache.symlink_to(real)
        self.assertIsNone(self.hook())


class ModelDrift(Base):
    script = "model_drift_watch.py"

    def transcript(self, *entries):
        path = self.tmp / "t.jsonl"
        path.write_text("".join(json.dumps(e) + "\n" for e in entries))
        return str(path)

    @staticmethod
    def assistant(model):
        return {"type": "assistant", "message": {"model": model, "content": []}}

    def hook(self, path, **kw):
        return self.run_hook({"session_id": "s", "transcript_path": path}, **kw)

    def test_first_sighting_only(self):
        path = self.transcript(self.assistant("claude-opus-5-5"))
        self.assertIn("claude-opus-5-5", self.hook(path)["systemMessage"])
        self.assertIsNone(self.hook(path))
        path = self.transcript(
            self.assistant("claude-opus-5-5"), self.assistant("claude-opus-5-6")
        )
        self.assertIn("claude-opus-5-6", self.hook(path)["systemMessage"])
        rows = (self.state / "model-drift-watch.jsonl").read_text().splitlines()
        self.assertEqual(
            [json.loads(r)["model"] for r in rows],
            ["claude-opus-5-5", "claude-opus-5-6"],
        )

    def test_ignores_non_assistant_text_and_synthetic(self):
        user = {
            "type": "user",
            "message": {"content": '"message":{"model":"evil-model"}'},
        }
        tool = {"type": "assistant", "message": {"model": "<synthetic>"}}
        self.assertIsNone(self.hook(self.transcript(user, tool)))
        self.assertIsNone(self.hook(str(self.tmp / "missing.jsonl")))
        self.assertIsNone(self.run_hook({"session_id": "s"}))

    def test_sentinel_and_linked_state(self):
        path = self.transcript(self.assistant("claude-sonnet-5-5"))
        self.state.mkdir()
        (self.state / "model-drift-watch.disabled").write_text("")
        self.assertIsNone(self.hook(path))
        (self.state / "model-drift-watch.disabled").unlink()
        victim = self.tmp / "victim"
        victim.write_text("keep\n")
        (self.state / "seen-models.txt").symlink_to(victim)
        self.assertIsNone(self.hook(path))
        self.assertEqual(victim.read_text(), "keep\n")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
