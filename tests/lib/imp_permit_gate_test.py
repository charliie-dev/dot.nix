"""Fixtures for conf.d/agent-hooks/imp_permit_gate.py and imp_permit.py, run by
tests/apps/imp-permit-gate.bats. mise is a stub (IMP_PERMIT_GATE_MISE) that answers
imp:weakens from a JSON spec and keeps a copy of each proposed content; the real rules are
covered by charliie-dev/meta's .github/tests/imp/test_weakens.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOOKS = Path(__file__).resolve().parents[2] / "conf.d" / "agent-hooks"
GATE, PERMIT = HOOKS / "imp_permit_gate.py", HOOKS / "imp_permit.py"

STUB = r"""#!/usr/bin/env python3
import json, os, shutil, sys, time
spec = json.load(open(os.environ["STUB_SPEC"]))
with open(os.environ["STUB_LOG"], "a") as f:
    f.write(json.dumps({"cwd": os.getcwd(), "argv": sys.argv[1:],
                        "content": open(sys.argv[5]).read()}) + "\n")
time.sleep(spec.get("sleep", 0))
sys.stdout.write(spec.get("stdout", ""))
sys.stderr.write(spec.get("stderr", ""))
sys.exit(spec.get("exit", 0))
"""

CONTRACT = "---\nid: c1\ntests: [a, b]\n---\n\n# C holds\n"


def weakens(*reasons):
    return {
        "exit": 1 if reasons else 0,
        "stdout": json.dumps({"weakens": list(reasons)}),
    }


class GateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.repo = self.tmp / "repo"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "docs" / "contract").mkdir(parents=True)
        (self.repo / ".imp.toml").write_text("approvals = 0\n")
        self.contract = self.repo / "docs" / "contract" / "c1.md"
        self.contract.write_text(CONTRACT)
        self.state = self.tmp / "state"
        self.spec_path, self.log = self.tmp / "spec.json", self.tmp / "calls.jsonl"
        stub = self.tmp / "mise"
        stub.write_text(STUB)
        stub.chmod(0o755)
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", ""),
            "TMPDIR": str(self.tmp),
            "IMP_PERMIT_GATE_MISE": str(stub),
            "IMP_PERMIT_STATE_DIR": str(self.state),
            "STUB_SPEC": str(self.spec_path),
            "STUB_LOG": str(self.log),
        }
        self.spec(weakens("test removed: b"))

    def spec(self, data):
        self.spec_path.write_text(json.dumps(data))

    def run_py(self, script, args=(), stdin="", env=None):
        r = subprocess.run(
            [sys.executable, "-IS", str(script), *args],
            input=stdin,
            capture_output=True,
            text=True,
            env={**self.env, **(env or {})},
            timeout=30,
            check=False,
        )
        return r

    def gate(self, tool="Edit", path=None, session="s1", env=None, cwd=None, **ti):
        ti.setdefault("file_path", str(path or self.contract))
        if tool == "Edit":
            ti.setdefault("old_string", "tests: [a, b]")
            ti.setdefault("new_string", "tests: [a]")
        payload = {
            "session_id": session,
            "tool_name": tool,
            "tool_input": ti,
            "cwd": str(cwd or self.repo),
        }
        r = self.run_py(GATE, stdin=json.dumps(payload), env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def permit(self, target="c1", session="s1", repo=None, minutes=None):
        args = ["--session", session, "--repo", str(repo or self.repo), target]
        if minutes is not None:
            args += ["--minutes", str(minutes)]
        return self.run_py(PERMIT, args)

    def calls(self):
        return (
            [json.loads(x) for x in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )

    def audit(self):
        p = self.state / "imp-permit-gate.jsonl"
        return (
            [json.loads(x)["event"] for x in p.read_text().splitlines()]
            if p.exists()
            else []
        )

    # ---- known-good ------------------------------------------------------------------------

    def test_out_of_scope_files_never_call_mise(self):
        (self.repo / "src").mkdir()
        (self.repo / "src" / "a.py").write_text("x")
        self.assertIsNone(
            self.gate(path=self.repo / "src" / "a.py", old_string="x", new_string="y")
        )
        self.assertIsNone(
            self.gate(
                "Write",
                path=self.repo / "docs" / "contract" / "behaviors.md",
                content="",
            )
        )
        other = self.tmp / "plain" / "docs" / "contract"
        other.mkdir(parents=True)
        self.assertIsNone(self.gate("Write", path=other / "c.md", content=""))
        self.assertIsNone(self.gate("Read"))
        self.assertEqual(self.calls(), [])

    def test_tightening_passes(self):
        self.spec(weakens())
        self.assertIsNone(self.gate(new_string="tests: [a, b, c]"))
        self.assertEqual(self.calls()[0]["argv"][3], "docs/contract/c1.md")
        self.assertEqual(self.calls()[0]["cwd"], str(self.repo))

    def test_edit_that_cannot_apply_is_left_to_the_tool(self):
        self.assertIsNone(self.gate(old_string="not in the file"))
        self.assertEqual(self.calls(), [])

    # ---- known-bad -------------------------------------------------------------------------

    def test_weakening_without_permit_is_denied_with_the_command(self):
        out = self.gate()
        self.assertEqual(out["permissionDecision"], "deny")
        reason = out["permissionDecisionReason"]
        self.assertIn("test removed: b", reason)
        self.assertIn(f"imp-permit --session s1 --repo {self.repo} c1", reason)
        self.assertEqual(self.calls()[0]["content"], CONTRACT.replace("[a, b]", "[a]"))
        self.assertEqual(self.audit(), ["deny"])

    def test_permit_allows_exactly_one_edit(self):
        r = self.permit()
        self.assertEqual(r.returncode, 0, r.stderr)
        out = self.gate()
        self.assertEqual(out["permissionDecision"], "allow")
        self.assertEqual(list((self.state / "imp-permits").glob("*.json")), [])
        self.assertEqual(self.gate()["permissionDecision"], "deny")
        self.assertEqual(self.audit(), ["permit-used", "deny"])

    def test_permit_is_bound_to_session_target_and_time(self):
        cases = {
            "other session": {"session": "s2"},
            "other target": {"target": ".imp.toml"},
        }
        for name, kw in cases.items():
            with self.subTest(name):
                self.assertEqual(self.permit(**kw).returncode, 0)
                self.assertEqual(self.gate()["permissionDecision"], "deny")
        self.permit(minutes=1)
        key = hashlib.sha256(f"s1\0{self.repo}\0c1".encode()).hexdigest()[:32]
        permit_file = self.state / "imp-permits" / f"{key}.json"
        data = json.loads(permit_file.read_text())
        data["expires"] = time.time() - 1
        permit_file.write_text(json.dumps(data))
        self.assertEqual(self.gate()["permissionDecision"], "deny")
        self.assertFalse(permit_file.exists())  # an expired permit is consumed too

    def test_write_and_multiedit_build_the_full_new_content(self):
        self.gate("Write", content="---\nid: c1\ntests: []\n---\n")
        self.gate(
            "MultiEdit",
            edits=[
                {"old_string": "tests: [a, b]", "new_string": "tests: [a]"},
                {"old_string": "# C holds", "new_string": "# C mostly holds"},
            ],
        )
        contents = [c["content"] for c in self.calls()]
        self.assertEqual(contents[0], "---\nid: c1\ntests: []\n---\n")
        self.assertEqual(
            contents[1],
            CONTRACT.replace("[a, b]", "[a]").replace("C holds", "C mostly holds"),
        )

    def test_imp_toml_target(self):
        self.spec(weakens("approvals lowered: 1 -> 0"))
        out = self.gate(
            "Write", path=self.repo / ".imp.toml", content="approvals = 0\n"
        )
        self.assertIn("--repo", out["permissionDecisionReason"])
        self.assertTrue(out["permissionDecisionReason"].rstrip().find(".imp.toml") > 0)
        self.permit(target=".imp.toml")
        self.assertEqual(
            self.gate("Write", path=self.repo / ".imp.toml", content="approvals = 0\n")[
                "permissionDecision"
            ],
            "allow",
        )

    # ---- spelling and scope (the target is decided by file identity) -----------------------

    def test_other_spellings_of_the_same_file_are_judged(self):
        alias = self.repo / "docs" / "c1-alias.md"
        os.link(
            self.contract, alias
        )  # hard link: same inode, path outside docs/contract
        link = self.tmp / "link"
        link.symlink_to(self.repo)
        paths = [alias, link / "docs" / "contract" / "c1.md"]
        if (self.repo / "DOCS").exists():  # case-insensitive file system (APFS default)
            paths += [
                self.repo / "docs" / "Contract" / "c1.md",
                self.repo / "docs" / "contract" / "C1.MD",
            ]
        for p in paths:
            with self.subTest(str(p)):
                out = self.gate(path=p)
                self.assertEqual(out["permissionDecision"], "deny")
                self.assertIn(f"--repo {self.repo} c1", out["permissionDecisionReason"])
                call = self.calls()[-1]
                self.assertEqual(call["argv"][3], "docs/contract/c1.md")
                self.assertEqual(call["cwd"], str(self.repo))
        if (self.repo / ".IMP.TOML").exists():
            self.spec(weakens("approvals lowered"))
            out = self.gate("Write", path=self.repo / ".IMP.TOML", content="")
            self.assertEqual(out["permissionDecision"], "deny")
            self.assertEqual(self.calls()[-1]["argv"][3], ".imp.toml")
        # The permit issued from the printed command is the one the gate takes.
        self.permit()
        self.assertEqual(self.gate(path=alias)["permissionDecision"], "allow")

    def test_spellings_the_tools_resolve_lexically_are_judged(self):
        # Write/Edit normalise file_path lexically (verified with the real tools), so these all
        # write c1.md / .imp.toml even though the kernel rejects them as given.
        c, r = str(self.contract), str(self.repo)
        contract_forms = [
            c + "/",
            c + "/.",
            c + "/../c1.md",
            r + "/docs/contract/nope/../c1.md",
            "docs/contract/nope/../c1.md",  # relative to cwd
            "./docs//contract/./c1.md",
        ]
        writes = {"Write": {"content": "---\nid: c1\ntests: []\n---\n"}, "Edit": {}}
        for p in contract_forms:
            for tool, kw in writes.items():
                with self.subTest(tool=tool, path=p):
                    n = len(self.calls())
                    out = self.gate(tool, path=p, **kw)
                    self.assertIsNotNone(out, "allowed without asking imp:weakens")
                    self.assertEqual(out["permissionDecision"], "deny")
                    self.assertEqual(len(self.calls()), n + 1)
                    self.assertEqual(self.calls()[-1]["argv"][3], "docs/contract/c1.md")
        self.spec(weakens("approvals lowered"))
        toml_edit = {"old_string": "approvals = 0", "new_string": "approvals = 1"}
        for p in (r + "/nope/../.imp.toml", r + "/.imp.toml/.", ".imp.toml/"):
            for tool, kw in (("Write", {"content": ""}), ("Edit", toml_edit)):
                with self.subTest(tool=tool, path=p):
                    out = self.gate(tool, path=p, **kw)
                    self.assertIsNotNone(out, "allowed without asking imp:weakens")
                    self.assertEqual(out["permissionDecision"], "deny")
                    self.assertEqual(self.calls()[-1]["argv"][3], ".imp.toml")
        for p in (r + "/docs/nope/../.imp.toml/.", r + "/src/x/../.git/"):
            with self.subTest(path=p):
                self.assertEqual(
                    self.gate("Write", path=p, content="")["permissionDecision"], "ask"
                )
        # A path that only looks like it climbs into docs/contract is left alone.
        n = len(self.calls())
        self.assertIsNone(
            self.gate("Write", path=r + "/docs/contract/../../src/a.py", content="")
        )
        self.assertEqual(len(self.calls()), n)

    def test_tilde_is_expanded_with_home_not_joined_to_cwd(self):
        home, elsewhere = self.tmp / "home", self.tmp / "elsewhere"
        home.mkdir()
        elsewhere.mkdir()
        env = {"HOME": str(home)}
        out = self.gate(path="~/../repo/docs/contract/c1.md", cwd=elsewhere, env=env)
        self.assertIsNotNone(out, "allowed without asking imp:weakens")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertEqual(self.calls()[-1]["argv"][3], "docs/contract/c1.md")
        self.assertEqual(self.calls()[-1]["cwd"], str(self.repo))
        for p in ("~/../repo/docs/contract/.git", "~/../repo/src/.imp.toml"):
            with self.subTest(path=p):
                out = self.gate("Write", path=p, content="", cwd=elsewhere, env=env)
                self.assertIsNotNone(out, "nested scope marker written without ask")
                self.assertEqual(out["permissionDecision"], "ask")
        # `~` on its own, and `~name` (not expanded by the tools) stays relative to cwd.
        (home / ".imp.toml").write_text("approvals = 0\n")
        self.spec(weakens("approvals lowered"))
        out = self.gate("Write", path="~/.imp.toml", content="", cwd=elsewhere, env=env)
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(f"--repo {home} .imp.toml", out["permissionDecisionReason"])
        n = len(self.calls())
        self.assertIsNone(
            self.gate("Write", path="~x/.imp.toml", content="", cwd=elsewhere, env=env)
        )
        self.assertEqual(len(self.calls()), n)

    def test_nested_imp_toml_does_not_shrink_the_scope(self):
        nested = self.repo / "docs" / ".imp.toml"
        out = self.gate("Write", path=nested, content="x = 1\n")
        self.assertEqual(out["permissionDecision"], "ask")
        self.assertIn("docs/.imp.toml", out["permissionDecisionReason"])
        nested.write_text("x = 1\n")  # the user allowed it, or Bash wrote it
        out = self.gate()
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertEqual(self.calls()[-1]["argv"][3], "docs/contract/c1.md")
        self.assertEqual(self.calls()[-1]["cwd"], str(self.repo))

    def test_git_file_inside_the_repo_does_not_end_the_search(self):
        fake = self.repo / "docs" / "contract" / ".git"
        out = self.gate("Write", path=fake, content="gitdir: ../../.git\n")
        self.assertEqual(out["permissionDecision"], "ask")
        out = self.gate("Write", path=self.repo / "src" / ".git" / "HEAD", content="")
        self.assertEqual(out["permissionDecision"], "ask")
        fake.write_text("gitdir: ../../.git\n")
        (self.repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        self.assertEqual(self.gate()["permissionDecision"], "deny")
        self.assertEqual(self.audit(), ["ask", "ask", "deny"])

    def test_nested_worktree_and_ordinary_files_are_not_asked(self):
        wt = self.repo / ".claude" / "worktrees" / "x"
        (wt / "docs" / "contract").mkdir(parents=True)
        (wt / ".git").write_text("gitdir: ../../../.git/worktrees/x\n")
        (wt / ".imp.toml").write_text("approvals = 0\n")
        (wt / "docs" / "contract" / "c1.md").write_text(CONTRACT)
        out = self.gate(path=wt / "docs" / "contract" / "c1.md")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn(f"--repo {wt} c1", out["permissionDecisionReason"])
        self.assertEqual(len(self.calls()), 1)  # judged for the worktree only
        self.spec(weakens())
        self.assertIsNone(
            self.gate("Write", path=wt / ".imp.toml", content="approvals = 1\n")
        )
        self.assertEqual(self.calls()[-1]["cwd"], str(wt))
        for p in (
            self.repo / ".git" / "info" / "exclude",
            self.repo / "src" / "git.py",
            self.repo / "docs" / "contract" / "c2.md",  # a new Contract
            self.repo / "docs" / "imp.toml.md",
        ):
            with self.subTest(str(p)):
                self.assertIsNone(self.gate("Write", path=p, content="x"))
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.audit(), ["deny"])

    # ---- boundary and failures (security type: undecidable means deny) ---------------------

    def test_helper_failures_deny_but_a_permit_still_overrides(self):
        cases = {
            "exit 2": {"exit": 2, "stderr": "cannot read"},
            "bad json": {"exit": 1, "stdout": "nope"},
            "exit 0 with reasons": {
                "exit": 0,
                "stdout": json.dumps({"weakens": ["x"]}),
            },
            "exit 1 without reasons": {
                "exit": 1,
                "stdout": json.dumps({"weakens": []}),
            },
            "timeout": {"sleep": 5, **weakens()},
        }
        for name, spec in cases.items():
            with self.subTest(name):
                self.spec(spec)
                out = self.gate(env={"IMP_PERMIT_GATE_TIMEOUT": "1"})
                self.assertEqual(out["permissionDecision"], "deny")
                self.assertIn("無法判定", out["permissionDecisionReason"])
        out = self.gate(env={"IMP_PERMIT_GATE_MISE": str(self.tmp / "missing")})
        self.assertIn("無法執行：FileNotFoundError", out["permissionDecisionReason"])
        self.permit()
        self.assertEqual(
            self.gate(env={"IMP_PERMIT_GATE_MISE": str(self.tmp / "missing")})[
                "permissionDecision"
            ],
            "allow",
        )

    def test_control_characters_in_reasons_are_stripped(self):
        self.spec(weakens("test removed: x\x1b[2J\u202eevil"))
        reason = self.gate()["permissionDecisionReason"]
        self.assertIn("test removed: x[2Jevil", reason)
        self.assertFalse(any(c in reason for c in "\x1b\u202e"))

    def test_permit_cli_validates_its_input(self):
        self.assertEqual(self.permit(repo=self.tmp).returncode, 2)  # no .imp.toml
        self.assertEqual(self.permit(target="../x").returncode, 2)
        self.assertEqual(self.permit(minutes=0).returncode, 2)

    # ---- own lifecycle and hostile state ---------------------------------------------------

    def test_sentinel_and_env_disable(self):
        self.assertIsNotNone(self.gate())
        self.assertIsNone(self.gate(env={"IMP_PERMIT_GATE_DISABLE": "1"}))
        self.state.mkdir(exist_ok=True)
        (self.state / "imp-permit-gate.disabled").write_text("")
        self.assertIsNone(self.gate())

    def test_linked_or_fifo_permits_and_audit_are_refused(self):
        victim = self.tmp / "victim"
        victim.write_text("keep")
        self.permit()
        permit_file = next((self.state / "imp-permits").glob("*.json"))
        real = permit_file.read_text()
        permit_file.unlink()
        (self.tmp / "planted.json").write_text(real)
        permit_file.symlink_to(self.tmp / "planted.json")
        self.assertEqual(self.gate()["permissionDecision"], "deny")
        permit_file.unlink()
        os.link(self.tmp / "planted.json", permit_file)  # hard link: nlink 2
        self.assertEqual(self.gate()["permissionDecision"], "deny")
        permit_file.unlink()
        os.mkfifo(permit_file)
        start = time.monotonic()
        self.assertEqual(self.gate()["permissionDecision"], "deny")
        self.assertLess(time.monotonic() - start, 10)
        audit = self.state / "imp-permit-gate.jsonl"
        audit.unlink()
        audit.symlink_to(victim)
        self.assertEqual(self.gate()["permissionDecision"], "deny")
        self.assertEqual(victim.read_text(), "keep")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
