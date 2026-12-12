"""Fixtures for conf.d/agent-hooks/imp_contract.py, run by tests/apps/imp-contract-hook.bats.

mise is a stub (IMP_CONTRACT_MISE) that answers from a JSON spec and logs each call, so the
hook's own logic is tested without the network or charliie-dev/meta; the real atoms are
covered by meta's .github/tests/imp/test_receipt.py.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOK = (
    Path(__file__).resolve().parents[2] / "conf.d" / "agent-hooks" / "imp_contract.py"
)

STUB = r"""#!/usr/bin/env python3
import json, os, sys, time
spec = json.load(open(os.environ["STUB_SPEC"]))
task = sys.argv[3]
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps({"cwd": os.getcwd(), "argv": sys.argv[1:]}) + "\n")
ans = spec.get(task, {"exit": 9, "stderr": "no such task"})
time.sleep(ans.get("sleep", 0))
sys.stdout.write(ans.get("stdout", ""))
sys.stderr.write(ans.get("stderr", ""))
sys.exit(ans.get("exit", 0))
"""

C1 = {
    "id": "c1",
    "title": "Guard asks",
    "tests": ["t one"],
    "path": "docs/contract/c1.md",
}
C0 = {"id": "c0", "title": "Style holds", "tests": [], "path": "docs/contract/c0.md"}


def missing(*ids):
    return {
        "exit": 1 if ids else 0,
        "stdout": json.dumps(
            {
                "missing": [
                    {
                        "id": i,
                        "title": "",
                        "reason": "no receipt",
                        "command": f"mise run imp:run {i}",
                    }
                    for i in ids
                ]
            }
        ),
    }


class HookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.repo = self.tmp / "repo"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "docs" / "contract").mkdir(parents=True)
        (self.repo / "src").mkdir()
        (self.repo / ".imp.toml").write_text("approvals = 0\n")
        (self.repo / "docs" / "contract" / "c1.md").write_text(
            "---\nid: c1\ncovers: [src/**]\n---\n"
        )
        self.state = self.tmp / "state"
        self.spec_path, self.log = self.tmp / "spec.json", self.tmp / "calls.jsonl"
        stub = self.tmp / "mise"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", ""),
            "IMP_CONTRACT_MISE": str(stub),
            "IMP_CONTRACT_STATE_DIR": str(self.state),
            # The contract-review nudge has its own test; elsewhere it would add text.
            "IMP_REVIEW_NUDGE_DISABLE": "1",
            "STUB_SPEC": str(self.spec_path),
            "STUB_LOG": str(self.log),
        }
        self.spec(
            {
                "imp:covers": {"stdout": json.dumps([C1])},
                "imp:check": {},
                "imp:verify": missing(),
            }
        )

    def spec(self, data):
        self.spec_path.write_text(json.dumps(data))

    def hook(self, mode, payload, env=None, timeout=20):
        r = subprocess.run(
            [sys.executable, "-IS", str(HOOK), mode],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env={**self.env, **(env or {})},
            timeout=timeout,
            check=False,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def edit(self, mode, path, session="s1", tool="Edit", cwd=None, env=None):
        return self.hook(
            mode,
            {
                "session_id": session,
                "tool_name": tool,
                "tool_input": {"file_path": str(path)},
                "cwd": str(cwd or self.repo),
            },
            env,
        )

    def stop(self, session="s1", env=None):
        return self.hook(
            "stop", {"session_id": session, "hook_event_name": "Stop"}, env
        )

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(x)["argv"][2] for x in self.log.read_text().splitlines()]

    def audit(self):
        p = self.state / "imp-contract.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def edit_both(self, path, session="s1"):
        first = self.edit("preflight", path, session)
        self.edit("pending", path, session)
        return first

    # ---- known-good ------------------------------------------------------------------------

    def test_outside_imp_repos_nothing_runs(self):
        other = self.tmp / "plain"
        (other / ".git").mkdir(parents=True)
        self.assertIsNone(self.edit("preflight", other / "x.py"))
        self.assertIsNone(self.edit("pending", other / "x.py"))
        self.assertEqual(self.calls(), [])

    def test_repo_without_covers_skips_mise(self):
        (self.repo / "docs" / "contract" / "c1.md").write_text(
            "---\nid: c1\ntests: []\n---\n"
        )
        self.assertIsNone(self.edit_both(self.repo / "src" / "a.py"))
        self.assertEqual(self.calls(), [])
        self.assertIsNone(self.stop())

    def test_uncovered_file_and_other_tools_pass(self):
        self.spec({"imp:covers": {"stdout": "[]"}})
        self.assertIsNone(self.edit_both(self.repo / "README"))
        self.assertIsNone(
            self.edit("preflight", self.repo / "src" / "a.py", tool="Read")
        )
        self.assertIsNone(self.stop())
        self.assertEqual(self.calls(), ["imp:covers"])

    def test_valid_receipts_let_stop_pass_and_clear_pending(self):
        self.edit_both(self.repo / "src" / "a.py")
        self.assertIsNone(self.stop())
        self.assertEqual(self.calls(), ["imp:covers", "imp:verify"])
        self.assertIsNone(self.stop())  # pending cleared: no second verify
        self.assertEqual(self.calls().count("imp:verify"), 1)

    # ---- known-bad -------------------------------------------------------------------------

    def test_reminds_once_per_contract_per_session(self):
        out = self.edit("preflight", self.repo / "src" / "a.py")
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        self.assertIn("`c1`", ctx)
        self.assertIn("mise run imp:run c1", ctx)
        self.assertIsNone(self.edit("preflight", self.repo / "src" / "b.py"))
        self.assertIsNotNone(
            self.edit("preflight", self.repo / "src" / "b.py", session="s2")
        )

    def test_missing_receipt_blocks_stop_with_the_command(self):
        self.spec(
            {
                "imp:covers": {"stdout": json.dumps([C1, C0])},
                "imp:verify": missing("c1"),
            }
        )
        self.edit_both(self.repo / "src" / "a.py")
        out = self.stop()
        self.assertEqual(out["decision"], "block")
        self.assertIn("mise run imp:run c1", out["reason"])
        verify = json.loads(self.log.read_text().splitlines()[-1])
        self.assertEqual(verify["argv"][3:], ["c1"])  # c0 has no tests: never asked for
        self.assertEqual(verify["cwd"], str(self.repo))

    def test_pending_without_preflight_still_records(self):
        self.spec(
            {"imp:covers": {"stdout": json.dumps([C1])}, "imp:verify": missing("c1")}
        )
        self.edit("pending", self.repo / "src" / "a.py", tool="Write")
        self.assertEqual(self.stop()["decision"], "block")

    def test_contract_edit_runs_check_and_returns_errors(self):
        self.spec(
            {
                "imp:covers": {"stdout": json.dumps([C1])},
                "imp:check": {
                    "exit": 1,
                    "stderr": "docs/contract/c1.md: test not found: t one\n",
                },
            }
        )
        out = self.edit("pending", self.repo / "docs" / "contract" / "c1.md")
        self.assertEqual(out["decision"], "block")
        self.assertIn("test not found: t one", out["reason"])
        self.spec(
            {
                "imp:covers": {"stdout": "[]"},
                "imp:check": {"exit": 1, "stderr": "bad toml"},
            }
        )
        self.assertIn(
            "bad toml", self.edit("pending", self.repo / ".imp.toml")["reason"]
        )
        self.spec({"imp:covers": {"stdout": "[]"}, "imp:check": {}})
        self.assertIsNone(self.edit("pending", self.repo / ".imp.toml"))

    def test_contract_write_shows_blast_once_per_frontmatter(self):
        blast = {
            "contract": "c1",
            "covered": 3,
            "outside": [
                {
                    "entity": "parse",
                    "type": "function",
                    "file": "src/a.rs",
                    "dependents": [
                        {
                            "name": "main",
                            "type": "function",
                            "file": "bin/m.rs",
                            "line": 7,
                        }
                    ],
                }
            ],
            "unseen": [".mise/tasks/x.py"],
            "incomplete": 1,
            "truncated": True,
        }
        self.spec(
            {
                "imp:covers": {"stdout": "[]"},
                "imp:check": {},
                "imp:blast": {"stdout": json.dumps(blast)},
            }
        )
        contract = self.repo / "docs" / "contract" / "c1.md"
        ctx = self.edit("pending", contract)["hookSpecificOutput"]["additionalContext"]
        for want in (
            "`parse`",
            "main（bin/m.rs:7）",
            ".mise/tasks/x.py",
            "1 個 entity",
            "上限",
        ):
            self.assertIn(want, ctx)
        self.assertIsNone(self.edit("pending", contract))
        contract.write_text("---\nid: c1\ncovers: [src/**, lib/**]\n---\n")
        self.assertIsNotNone(self.edit("pending", contract))
        self.assertEqual(self.calls().count("imp:blast"), 2)
        # Another session asks again; behaviors.md and .imp.toml never ask.
        self.assertIsNotNone(self.edit("pending", contract, session="s2"))
        (self.repo / "docs" / "contract" / "behaviors.md").write_text("---\n---\n")
        self.edit("pending", self.repo / "docs" / "contract" / "behaviors.md")
        self.edit("pending", self.repo / ".imp.toml")
        self.assertEqual(self.calls().count("imp:blast"), 3)

    def test_contract_review_nudge_once_per_contract_per_session(self):
        contract = self.repo / "docs" / "contract" / "c1.md"
        empty = {"contract": "c1", "covered": 1, "outside": [], "unseen": []}
        self.spec(
            {
                "imp:covers": {"stdout": "[]"},
                "imp:check": {},
                "imp:blast": {"stdout": json.dumps(empty)},
            }
        )
        on = {"IMP_REVIEW_NUDGE_DISABLE": "0"}

        def pending(path, session="s1", env=on):
            return self.hook(
                "pending",
                {
                    "session_id": session,
                    "tool_name": "Edit",
                    "tool_input": {"file_path": str(path)},
                    "cwd": str(self.repo),
                },
                env=env,
            )

        ctx = pending(contract)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("contract-review", ctx)
        self.assertIn("docs/contract/c1.md", ctx)
        contract.write_text("---\nid: c1\ncovers: [src/**]\n---\n\n# Body changed\n")
        self.assertIsNone(pending(contract))
        self.assertIsNotNone(pending(contract, session="s2"))
        # behaviors.md, .imp.toml and a failing check never nudge.
        (self.repo / "docs" / "contract" / "behaviors.md").write_text("x\n")
        self.assertIsNone(
            pending(self.repo / "docs" / "contract" / "behaviors.md", "s3")
        )
        self.assertIsNone(pending(self.repo / ".imp.toml", "s3"))
        self.spec({"imp:covers": {"stdout": "[]"}, "imp:check": {"exit": 1}})
        self.assertNotIn(
            "contract-review", pending(contract, session="s4").get("reason", "")
        )
        self.state.mkdir(exist_ok=True)
        (self.state / "imp-review-nudge.disabled").write_text("")
        self.spec({"imp:covers": {"stdout": "[]"}, "imp:check": {}})
        self.assertIsNone(pending(contract, session="s5"))

    def test_blast_stays_quiet_without_findings_errors_or_when_disabled(self):
        contract = self.repo / "docs" / "contract" / "c1.md"
        empty = {"contract": "c1", "covered": 1, "outside": [], "unseen": []}
        self.spec(
            {
                "imp:covers": {"stdout": "[]"},
                "imp:check": {},
                "imp:blast": {"stdout": json.dumps(empty)},
            }
        )
        self.assertIsNone(self.edit("pending", contract))
        self.spec(
            {
                "imp:covers": {"stdout": "[]"},
                "imp:check": {},
                "imp:blast": {"exit": 2, "stderr": "sem not found: sem"},
            }
        )
        self.assertIsNone(self.edit("pending", contract, session="s2"))
        self.assertIn("sem not found", self.audit()[-1]["error"])
        before = self.calls().count("imp:blast")
        self.assertIsNone(
            self.hook(
                "pending",
                {
                    "session_id": "s3",
                    "tool_name": "Edit",
                    "tool_input": {"file_path": str(contract)},
                },
                env={"IMP_BLAST_DISABLE": "1"},
            )
        )
        self.state.mkdir(exist_ok=True)
        (self.state / "imp-blast.disabled").write_text("")
        self.assertIsNone(self.edit("pending", contract, session="s4"))
        self.assertEqual(self.calls().count("imp:blast"), before)
        # imp:check still ran for both.
        self.assertEqual(self.calls()[-1], "imp:check")

    # ---- boundary --------------------------------------------------------------------------

    def test_loop_guard_releases_on_third_identical_stop(self):
        self.spec(
            {"imp:covers": {"stdout": json.dumps([C1])}, "imp:verify": missing("c1")}
        )
        self.edit_both(self.repo / "src" / "a.py")
        self.assertEqual(self.stop()["decision"], "block")
        self.assertEqual(self.stop()["decision"], "block")
        out = self.stop()
        self.assertNotIn("decision", out)
        self.assertIn("c1", out["systemMessage"])
        self.assertEqual(self.audit()[-1]["event"], "loop-release")
        self.assertIsNone(self.stop())  # pending cleared after release

    def test_changing_missing_set_resets_same_but_total_caps(self):
        c2 = {**C1, "id": "c2"}
        self.spec(
            {
                "imp:covers": {"stdout": json.dumps([C1, c2])},
                "imp:verify": missing("c1"),
            }
        )
        self.edit_both(self.repo / "src" / "a.py")
        for i in range(5):
            self.spec({"imp:verify": missing("c1" if i % 2 else "c2")})
            self.assertEqual(self.stop()["decision"], "block", i)
        self.assertIn("systemMessage", self.stop())
        self.assertEqual(self.audit()[-1]["total"], 6)

    def test_forced_limits_release_on_first_stop(self):
        self.spec(
            {"imp:covers": {"stdout": json.dumps([C1])}, "imp:verify": missing("c1")}
        )
        self.edit_both(self.repo / "src" / "a.py")
        self.assertIn("systemMessage", self.stop(env={"IMP_CONTRACT_SAME_LIMIT": "1"}))

    def test_git_boundary_stops_root_search(self):
        nested = self.repo / "vendor" / "sub"
        (nested / ".git").mkdir(parents=True)
        (nested / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        self.assertIsNone(self.edit_both(nested / "x.py"))
        # A worktree or submodule: a .git file whose gitdir has a HEAD.
        wt = self.repo / "wt"
        wt.mkdir()
        (wt / ".git").write_text("gitdir: ../vendor/sub/.git\n")
        self.assertIsNone(self.edit_both(wt / "x.py"))
        self.assertEqual(self.calls(), [])

    def test_stray_git_or_imp_toml_does_not_end_root_search(self):
        self.spec(
            {
                "imp:covers": {"stdout": json.dumps([C1])},
                "imp:check": {"exit": 1, "stderr": "c1: covers changed\n"},
            }
        )
        contract = self.repo / "docs" / "contract" / "c1.md"
        (self.repo / "docs" / ".imp.toml").write_text("x = 1\n")
        out = self.edit("pending", contract)
        self.assertEqual(out["decision"], "block")
        self.assertIn("covers changed", out["reason"])
        (self.repo / "docs" / ".imp.toml").unlink()
        for fake in ("", "x\n", "gitdir: /nonexistent\n"):
            with self.subTest(repr(fake)):
                (self.repo / "docs" / "contract" / ".git").write_text(fake)
                self.assertEqual(
                    self.edit("pending", contract, session=f"s{len(fake)}")["decision"],
                    "block",
                )
        cwds = {json.loads(x)["cwd"] for x in self.log.read_text().splitlines()}
        self.assertEqual(cwds, {str(self.repo)})
        # An empty .git directory is not a repository either.
        (self.repo / "docs" / "contract" / ".git").unlink()
        (self.repo / "src" / "sub" / ".git").mkdir(parents=True)
        out = self.edit("preflight", self.repo / "src" / "sub" / "a.py", session="z")
        self.assertIn("`c1`", out["hookSpecificOutput"]["additionalContext"])

    def test_other_spellings_of_a_contract_still_run_check(self):
        self.spec(
            {
                "imp:covers": {"stdout": "[]"},
                "imp:check": {},
                "imp:blast": {
                    "stdout": json.dumps(
                        {"contract": "c1", "covered": 1, "outside": [], "unseen": ["x"]}
                    )
                },
            }
        )
        contract = self.repo / "docs" / "contract" / "c1.md"
        alias = self.repo / "docs" / "c1-alias.md"
        os.link(contract, alias)
        paths = [alias]
        if (self.repo / "DOCS").exists():  # case-insensitive file system (APFS default)
            paths += [
                self.repo / "docs" / "Contract" / "c1.md",
                self.repo / "docs" / "contract" / "C1.MD",
                self.repo / ".IMP.TOML",
            ]
        for i, p in enumerate(paths):
            with self.subTest(str(p)):
                before = self.calls().count("imp:check")
                self.edit("pending", p, session=f"v{i}")
                self.assertEqual(self.calls().count("imp:check"), before + 1)
        blasts = [
            json.loads(x)["argv"][3:]
            for x in self.log.read_text().splitlines()
            if json.loads(x)["argv"][2] == "imp:blast"
        ]
        self.assertTrue(blasts)
        self.assertEqual({tuple(b) for b in blasts}, {("docs/contract/c1.md",)})

    def test_lexical_spellings_of_a_contract_still_run_check(self):
        # Write/Edit resolve these lexically to c1.md / .imp.toml (verified with the real tools).
        self.spec({"imp:covers": {"stdout": "[]"}, "imp:check": {}})
        c, r = str(self.repo / "docs" / "contract" / "c1.md"), str(self.repo)
        forms = [
            c + "/",
            c + "/.",
            c + "/../c1.md",
            r + "/docs/contract/nope/../c1.md",
            "docs/contract/nope/../c1.md",  # relative to cwd
            r + "/nope/../.imp.toml",
            r + "/.imp.toml/.",
        ]
        for i, p in enumerate(forms):
            with self.subTest(p):
                before = self.calls().count("imp:check")
                self.edit("pending", p, session=f"l{i}")
                self.assertEqual(self.calls().count("imp:check"), before + 1)

    def test_tilde_paths_expand_with_home_not_cwd(self):
        home, elsewhere = self.tmp / "home", self.tmp / "elsewhere"
        home.mkdir()
        elsewhere.mkdir()
        env = {"HOME": str(home)}
        out = self.edit("preflight", "~/../repo/src/a.py", cwd=elsewhere, env=env)
        self.assertIsNotNone(out)
        self.assertIn("`c1`", out["hookSpecificOutput"]["additionalContext"])
        self.spec({"imp:covers": {"stdout": "[]"}, "imp:check": {}})
        before = self.calls().count("imp:check")
        self.edit(
            "pending",
            "~/../repo/docs/contract/c1.md",
            session="t",
            cwd=elsewhere,
            env=env,
        )
        self.assertEqual(self.calls().count("imp:check"), before + 1)

    def test_control_and_bidi_characters_are_stripped(self):
        evil = {**C1, "title": "ok\x1b[31m\u202eevil\u2066"}
        self.spec({"imp:covers": {"stdout": json.dumps([evil])}})
        ctx = self.edit("preflight", self.repo / "src" / "a.py")["hookSpecificOutput"][
            "additionalContext"
        ]
        self.assertIn("ok[31mevil", ctx)
        self.assertFalse(any(c in ctx for c in "\x1b\u202e\u2066"))

    # ---- own lifecycle and failures --------------------------------------------------------

    def test_sentinel_and_env_disable_every_mode(self):
        self.spec(
            {"imp:covers": {"stdout": json.dumps([C1])}, "imp:verify": missing("c1")}
        )
        self.edit_both(self.repo / "src" / "a.py")
        self.assertIsNotNone(self.stop())
        self.assertIsNone(self.stop(env={"IMP_CONTRACT_DISABLE": "1"}))
        (self.state / "imp-contract.disabled").write_text("")
        self.assertIsNone(
            self.edit("preflight", self.repo / "src" / "c.py", session="s9")
        )
        self.assertIsNone(self.stop())
        (self.state / "imp-contract.disabled").unlink()
        self.assertIsNotNone(self.stop())

    def test_helper_failures_release_stop_with_audit(self):
        cases = {
            "verify exit 2": {"imp:verify": {"exit": 2, "stderr": "missing config"}},
            "bad json": {"imp:verify": {"exit": 1, "stdout": "not json"}},
            "no task": {},
            "timeout": {"imp:verify": {"sleep": 5, **missing("c1")}},
        }
        for i, (name, spec) in enumerate(cases.items()):
            with self.subTest(name):
                session = f"f{i}"
                self.spec({"imp:covers": {"stdout": json.dumps([C1])}})
                self.edit_both(self.repo / "src" / "a.py", session)
                self.spec(spec)
                out = self.stop(session, env={"IMP_CONTRACT_TIMEOUT": "1"})
                self.assertIn("systemMessage", out)
                self.assertEqual(self.audit()[-1]["event"], "error-release")

    def test_missing_mise_and_broken_covers_never_block_edits(self):
        self.spec({"imp:covers": {"exit": 2, "stderr": "boom"}})
        self.assertIsNone(self.edit_both(self.repo / "src" / "a.py"))
        self.assertIsNone(self.edit("preflight", self.repo / "src" / "a.py") or None)
        out = self.hook(
            "preflight",
            {
                "session_id": "s",
                "tool_name": "Edit",
                "tool_input": {"file_path": str(self.repo / "src" / "a.py")},
            },
            env={"IMP_CONTRACT_MISE": str(self.tmp / "nope")},
        )
        self.assertIsNone(out)
        self.assertIsNone(self.hook("stop", ["not", "a", "dict"]))

    def test_state_and_audit_targets_refuse_links_and_fifos(self):
        self.spec(
            {"imp:covers": {"stdout": json.dumps([C1])}, "imp:verify": missing("c1")}
        )
        (self.state / "imp-contract").mkdir(parents=True)
        victim = self.tmp / "victim"
        victim.write_text("keep")
        (self.state / "imp-contract" / "s1.json").symlink_to(victim)
        self.assertIsNone(self.edit("preflight", self.repo / "src" / "a.py"))
        self.assertEqual(victim.read_text(), "keep")
        # FIFO as state file: refused without hanging.
        os.mkfifo(self.state / "imp-contract" / "s2.json")
        start = time.monotonic()
        self.assertIsNone(
            self.edit("preflight", self.repo / "src" / "a.py", session="s2")
        )
        self.assertLess(time.monotonic() - start, 10)
        # Audit log as FIFO and as symlink: release still happens, nothing written elsewhere.
        os.mkfifo(self.state / "imp-contract.jsonl")
        self.edit_both(self.repo / "src" / "a.py", "s3")
        self.assertIn(
            "systemMessage", self.stop("s3", env={"IMP_CONTRACT_SAME_LIMIT": "1"})
        )
        (self.state / "imp-contract.jsonl").unlink()
        (self.state / "imp-contract.jsonl").symlink_to(victim)
        self.edit_both(self.repo / "src" / "a.py", "s4")
        self.assertIn(
            "systemMessage", self.stop("s4", env={"IMP_CONTRACT_SAME_LIMIT": "1"})
        )
        self.assertEqual(victim.read_text(), "keep")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
