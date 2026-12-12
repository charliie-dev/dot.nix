"""Fixtures for conf.d/agent-hooks/always_on_size_gate.py, run by tests/apps/always-on-size-gate.bats.

Covers the suppress-reason fix ported from GGGODLIN/gggodlin-cc-harness at bdd1135 (upstream added no
test for it): an Edit or MultiEdit may not re-authorize growth by putting back a suppress note the file
already had.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Running the gate must not leave __pycache__ beside it in conf.d/.
sys.dont_write_bytecode = True

GATE = (
    Path(__file__).resolve().parents[2]
    / "conf.d"
    / "agent-hooks"
    / "always_on_size_gate.py"
)
OLD_NOTE = "<!-- size-gate-suppress: migration window for the old rules -->"
NEW_NOTE = "<!-- size-gate-suppress: incident runbook needs this today -->"
GROWTH = "x" * 400


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.home = self.tmp / "claude"
        self.home.mkdir()
        self.target = self.home / "CLAUDE.md"
        # Already at the cap, so any net growth needs a new suppress reason.
        body = f"# Rules\n{OLD_NOTE}\n"
        self.target.write_text(
            body + "y" * (200 - len(body.encode())), encoding="utf-8"
        )
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.tmp),
            "ALWAYS_ON_SIZE_GATE_CLAUDE_HOME": str(self.home),
            "ALWAYS_ON_SIZE_GATE_LOG_PATH": str(self.tmp / "audit.jsonl"),
            "ALWAYS_ON_SIZE_GATE_CLAUDE_CAP": "200",
        }

    def run_gate(self, tool_name, tool_input):
        payload = {
            "hook_event_name": "PreToolUse",
            "session_id": "size-gate-test",
            "cwd": str(self.tmp),
            "tool_name": tool_name,
            "tool_input": {"file_path": str(self.target), **tool_input},
        }
        proc = subprocess.run(
            [sys.executable, "-IS", str(GATE)],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=self.env,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # An allow prints "{}"; a deny carries hookSpecificOutput.
        out = json.loads(proc.stdout.strip() or "{}")
        return out.get("hookSpecificOutput", {}).get("permissionDecision", "allow")

    def test_growth_without_any_note_is_denied(self):
        self.assertEqual(
            self.run_gate(
                "Edit",
                {"old_string": "# Rules\n", "new_string": f"# Rules\n{GROWTH}\n"},
            ),
            "deny",
        )

    def test_edit_putting_back_an_existing_note_is_denied(self):
        decision = self.run_gate(
            "Edit", {"old_string": OLD_NOTE, "new_string": f"{OLD_NOTE}\n{GROWTH}"}
        )
        self.assertEqual(decision, "deny")

    def test_multiedit_putting_back_an_existing_note_is_denied(self):
        decision = self.run_gate(
            "MultiEdit",
            {
                "edits": [
                    {"old_string": OLD_NOTE, "new_string": f"{OLD_NOTE}\n{GROWTH}"},
                    {"old_string": "# Rules", "new_string": "# Rules (v2)"},
                ]
            },
        )
        self.assertEqual(decision, "deny")

    def test_new_note_still_passes(self):
        self.assertEqual(
            self.run_gate(
                "Edit",
                {
                    "old_string": "# Rules\n",
                    "new_string": f"# Rules\n{NEW_NOTE}\n{GROWTH}\n",
                },
            ),
            "allow",
        )
        self.assertEqual(
            self.run_gate(
                "MultiEdit",
                {
                    "edits": [
                        {
                            "old_string": "# Rules\n",
                            "new_string": f"# Rules\n{NEW_NOTE}\n{GROWTH}\n",
                        }
                    ]
                },
            ),
            "allow",
        )

    def test_second_copy_of_an_existing_note_counts_as_new(self):
        # A reason that appears more often than before is a new authorization, as for Write.
        decision = self.run_gate(
            "Edit",
            {
                "old_string": "# Rules\n",
                "new_string": f"# Rules\n{OLD_NOTE}\n{GROWTH}\n",
            },
        )
        self.assertEqual(decision, "allow")

    def test_shrinking_edit_passes_without_a_note(self):
        self.assertEqual(
            self.run_gate("Edit", {"old_string": f"{OLD_NOTE}\n", "new_string": ""}),
            "allow",
        )


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
