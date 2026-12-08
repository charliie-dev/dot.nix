"""Fixtures for conf.d/agent-hooks/pr_review_report_write_gate.py, run by
tests/apps/pr-review-report-write-gate.bats."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE = (
    Path(__file__).resolve().parents[2]
    / "conf.d"
    / "agent-hooks"
    / "pr_review_report_write_gate.py"
)


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.state = self.tmp / "state"
        self.root = self.tmp / "xdg-state" / "pr-review" / "reports"
        (self.root / "repo" / "sets").mkdir(parents=True)
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.tmp / "home"),
            "XDG_STATE_HOME": str(self.tmp / "xdg-state"),
            "PR_REVIEW_REPORT_WRITE_GATE_STATE_DIR": str(self.state),
        }

    def run_gate(self, payload, env=None):
        r = subprocess.run(
            [sys.executable, "-IS", str(GATE)],
            input=payload if isinstance(payload, str) else json.dumps(payload),
            capture_output=True,
            text=True,
            env={**self.env, **(env or {})},
            timeout=10,
            check=False,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def write(self, path, tool="Write", cwd=None, env=None):
        payload = {
            "session_id": "s1",
            "tool_name": tool,
            "tool_input": {"file_path": str(path)},
        }
        if cwd:
            payload["cwd"] = str(cwd)
        return self.run_gate(payload, env)

    def denied(self, out, code):
        self.assertIsNotNone(out)
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["permissionDecision"], "deny")
        rows = [
            json.loads(x)
            for x in (self.state / "pr-review-report-write-gate.jsonl")
            .read_text()
            .splitlines()
        ]
        self.assertEqual(rows[-1]["reason"], code)

    # ---- known-good: drafts at canonical places and unrelated files pass ------------------

    def test_canonical_drafts_pass(self):
        for rel in (
            "repo/pr-12-review.audit.draft.md",
            "repo/local-0123456789ab-review.audit.draft.md",
            "repo/sets/set-a1.b_2-review.audit.draft.md",
        ):
            with self.subTest(rel):
                self.assertIsNone(self.write(self.root / rel))
        for tool in ("Edit", "MultiEdit"):
            self.assertIsNone(
                self.write(self.root / "repo/pr-1-review.audit.draft.md", tool)
            )

    def test_other_files_and_tools_pass(self):
        self.assertIsNone(self.write(self.tmp / "notes.md"))
        self.assertIsNone(self.write(self.root / "repo" / "scratch.md"))
        self.assertIsNone(
            self.run_gate(
                {"tool_name": "Read", "tool_input": {"file_path": "pr-1-review.md"}}
            )
        )
        self.assertIsNone(self.run_gate("not json"))

    # ---- known-bad: finals anywhere, drafts off the canonical layout ----------------------

    def test_final_and_audit_reports_are_denied_everywhere(self):
        for path in (
            self.root / "repo/pr-12-review.md",
            self.root / "repo/pr-12-review.audit.md",
            self.root / "repo/sets/set-x-review.md",
            self.root / "repo/local-0123456789ab-review.audit.md",
            self.tmp / "elsewhere" / "PR-7-Review.md",
        ):
            with self.subTest(str(path)):
                self.denied(self.write(path), "FINAL_REPORT_PATH")

    def test_drafts_off_layout_are_denied(self):
        for path in (
            self.tmp / "pr-1-review.audit.draft.md",
            self.root / "pr-1-review.audit.draft.md",
            self.root / "repo/extra/pr-1-review.audit.draft.md",
            self.root / "repo/sets/pr-1-review.audit.draft.md",
            self.root / "repo/set-x-review.audit.draft.md",
            self.root / "repo/PR-1-review.audit.draft.md",
        ):
            with self.subTest(str(path)):
                self.denied(self.write(path), "DRAFT_REPORT_PATH")

    # ---- boundary: relative paths, symlinks, env root -------------------------------------

    def test_relative_paths_use_cwd(self):
        self.assertIsNone(
            self.write("pr-3-review.audit.draft.md", cwd=self.root / "repo")
        )
        self.denied(
            self.write("pr-3-review.audit.draft.md", cwd=self.tmp),
            "DRAFT_REPORT_PATH",
        )
        self.assertIsNone(self.write("pr-3-review.md"))  # no cwd: cannot place it

    def test_symlinked_draft_is_judged_by_its_target(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (self.root / "linked").symlink_to(outside)
        self.denied(
            self.write(self.root / "linked/pr-1-review.audit.draft.md"),
            "DRAFT_REPORT_PATH",
        )

    def test_explicit_root_env(self):
        other = self.tmp / "custom"
        (other / "r").mkdir(parents=True)
        env = {"PR_REVIEW_REPORT_ROOT": str(other)}
        self.assertIsNone(self.write(other / "r/pr-1-review.audit.draft.md", env=env))
        self.denied(
            self.write(self.root / "repo/pr-1-review.audit.draft.md", env=env),
            "DRAFT_REPORT_PATH",
        )

    # ---- own lifecycle --------------------------------------------------------------------

    def test_sentinel_and_env_disable(self):
        final = self.root / "repo/pr-1-review.md"
        self.assertIsNone(
            self.write(final, env={"PR_REVIEW_REPORT_WRITE_GATE_DISABLE": "1"})
        )
        self.state.mkdir(exist_ok=True)
        (self.state / "pr-review-report-write-gate.disabled").write_text("")
        self.assertIsNone(self.write(final))

    def test_linked_audit_log_is_refused(self):
        victim = self.tmp / "victim"
        victim.write_text("keep")
        self.state.mkdir()
        (self.state / "pr-review-report-write-gate.jsonl").symlink_to(victim)
        out = self.write(self.root / "repo/pr-1-review.md")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(victim.read_text(), "keep")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
