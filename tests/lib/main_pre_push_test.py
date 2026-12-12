"""Synthetic histories fed to conf.d/git-hooks/main_pre_push.py, run by tests/apps/main-pre-push.bats.

Each test builds commits with git plumbing in a temporary repository whose remote-tracking
refs are written by hand; nothing is pushed and no network is used. Git runs with a temporary
HOME and no global or system config.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

HOOK = Path(__file__).resolve().parents[2] / "conf.d" / "git-hooks" / "main_pre_push.py"
ZERO = "0" * 40


class MainPrePushTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="main-pre-push.")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "repo"
        home = Path(temp.name) / "home"
        home.mkdir()
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid",
        }
        subprocess.run(
            ["git", "init", "-q", "-b", "main", str(self.root)],
            check=True,
            env=self.env,
        )
        self.count = 0
        self.base = self.commit()
        self.ref("refs/remotes/origin/main", self.base)

    def git(self, *args, stdin=None):
        result = subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True,
            text=True,
            input=stdin,
            env=self.env,
            check=False,
        )
        self.assertEqual(result.returncode, 0, (args, result.stderr))
        return result.stdout.strip()

    def commit(self, *parents):
        self.count += 1
        blob = self.git("hash-object", "-w", "--stdin", stdin=f"{self.count}\n")
        tree = self.git("mktree", stdin=f"100644 blob {blob}\tf\n")
        args = ["commit-tree", tree, "-m", f"c{self.count}"]
        for parent in parents:
            args += ["-p", parent]
        return self.git(*args)

    def ref(self, name, oid):
        self.git("update-ref", name, oid)

    def push(self, remote, local, remote_oid, ref="refs/heads/main"):
        result = subprocess.run(
            [sys.executable, "-IS", str(HOOK), remote],
            input=f"refs/heads/main {local} {ref} {remote_oid}\n",
            capture_output=True,
            text=True,
            cwd=self.root,
            env=self.env,
            timeout=30,
            check=False,
        )
        return "refused" if result.returncode else "pass"

    def test_merges_pass_and_direct_commits_are_refused(self):
        direct = self.commit(self.base)
        feature = self.commit(self.commit(self.base))
        merge = self.commit(self.base, feature)
        self.assertEqual(self.push("origin", merge, self.base), "pass")
        self.assertEqual(self.push("origin", direct, self.base), "refused")
        self.assertEqual(self.push("origin", feature, self.base), "refused")
        self.assertEqual(self.push("origin", direct, ZERO), "pass")

    def remote(self, name):
        self.git("config", f"remote.{name}.url", f"https://example.invalid/{name}.git")

    def test_upstream_sync_passes_by_default(self):
        synced = self.commit(self.commit(self.base))
        self.remote("upstream")
        self.ref("refs/remotes/upstream/main", synced)
        self.assertEqual(self.push("origin", synced, self.base), "pass")

    def test_a_sync_ref_without_a_configured_remote_is_not_trusted(self):
        # `git update-ref refs/remotes/upstream/main HEAD` with no upstream remote.
        direct = self.commit(self.base)
        self.ref("refs/remotes/upstream/main", direct)
        self.assertEqual(self.push("origin", direct, self.base), "refused")
        self.git("config", "--add", "main-pre-push.syncFrom", "mirror-src")
        self.ref("refs/remotes/mirror-src/main", direct)
        self.assertEqual(self.push("origin", direct, self.base), "refused")
        self.remote("mirror-src")
        self.assertEqual(self.push("origin", direct, self.base), "pass")

    def test_a_contributor_fork_main_is_not_trusted(self):
        feature = self.commit(self.commit(self.base))
        self.ref("refs/remotes/fork/main", feature)
        self.assertEqual(self.push("origin", feature, self.base), "refused")

    def test_a_direct_commit_first_pushed_to_a_new_remote_is_not_trusted(self):
        direct = self.commit(self.base)
        self.assertEqual(self.push("scratch", direct, ZERO), "pass")
        self.ref("refs/remotes/scratch/main", direct)
        self.assertEqual(self.push("origin", direct, self.base), "refused")

    def test_configured_sync_remotes_replace_the_default(self):
        mirrored = self.commit(self.commit(self.base))
        self.remote("origin")
        self.remote("upstream")
        self.ref("refs/remotes/origin/main", mirrored)
        self.ref("refs/remotes/upstream/main", mirrored)
        self.git("config", "--add", "main-pre-push.syncFrom", "origin")
        # Mirroring origin's main to a second remote passes once origin is listed.
        self.assertEqual(self.push("mirror", mirrored, self.base), "pass")
        # upstream is no longer trusted once the list is set without it.
        self.ref("refs/remotes/origin/main", self.base)
        self.assertEqual(self.push("origin", mirrored, self.base), "refused")
        self.git("config", "--replace-all", "main-pre-push.syncFrom", "")
        self.assertEqual(self.push("mirror", mirrored, self.base), "refused")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
