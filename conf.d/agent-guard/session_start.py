"""SessionStart: put the agent-only rm first on PATH, then warm up on the repository.

Claude Code sources $CLAUDE_ENV_FILE before every Bash call. Hosts that do not set
it (Grok, older Claude Code) get no PATH change.

The warm-up reports leftovers in the git repository the session starts in: trunk
commits not pushed, stashes, branches already merged or whose upstream is gone,
uncommitted changes in other worktrees, and agent-guard snapshot refs. It only
reports; any git failure or a slow repository skips that item.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import time

BIN = "@bin@"
GIT = "@git@"
BUDGET = 3.0
LISTED = 5
SNAPSHOTS = "refs/agent-safety"
TRUNKS = {"main", "master"}
STARTED = time.monotonic()


def git(cwd, *args):
    remaining = BUDGET - (time.monotonic() - STARTED)
    if remaining <= 0:
        return None
    try:
        result = subprocess.run(
            [GIT, "-C", cwd, *args],
            capture_output=True,
            text=True,
            timeout=min(remaining, 1.5),
            check=False,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.splitlines() if result.returncode == 0 else None


def exists(top, ref):
    return git(top, "rev-parse", "--verify", "--quiet", ref) is not None


def merge_base(top):
    """The branch merged work lands on: origin/HEAD, else origin's or the local main."""
    head = git(top, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    if head:
        return head[0]
    for name in ("main", "master"):
        for ref in (f"origin/{name}", name):
            if exists(top, ref):
                return ref
    return None


def listed(items):
    shown = ", ".join(items[:LISTED])
    return shown + (f" (+{len(items) - LISTED} more)" if len(items) > LISTED else "")


def report(cwd):
    top = git(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return []
    top = top[0]
    lines = []
    # Cheap and the item nothing else cleans up: before the per-worktree status calls
    # can use up the time budget.
    snapshots = git(top, "for-each-ref", "--format=%(refname)", SNAPSHOTS)
    current = git(top, "branch", "--show-current")
    current = current[0] if current else None
    tracks = git(
        top,
        "for-each-ref",
        "--format=%(refname:short)\t%(upstream:short)\t%(upstream:track)",
        "refs/heads",
    )
    tracks = [t.split("\t") for t in tracks or []]
    for name, upstream, track in tracks:
        if name not in TRUNKS:
            continue
        if upstream:
            ahead = re.search(r"ahead (\d+)", track)
            count = ahead.group(1) if ahead else "0"
        elif exists(top, f"refs/remotes/origin/{name}"):
            # Pushed without -u: compare with origin's copy instead.
            upstream = f"origin/{name}"
            found = git(top, "rev-list", "--count", f"{upstream}..{name}")
            count = found[0] if found else "0"
        else:
            continue
        if count != "0":
            lines.append(f"{name} is {count} commit(s) ahead of {upstream}")
    stashes = git(top, "stash", "list", "--format=%gd %s")
    if stashes:
        lines.append(f"{len(stashes)} stash(es): {listed(stashes)}")
    base = merge_base(top)
    if base:
        tip = git(top, "rev-parse", base)
        develop = git(top, "config", "--get", "gitflow.branch.develop") or []
        skip = {*TRUNKS, current, *develop}
        merged = []
        for entry in (
            git(
                top,
                "for-each-ref",
                "--merged",
                base,
                "--format=%(refname:short)\t%(objectname)\t%(worktreepath)",
                "refs/heads",
            )
            or []
        ):
            name, oid, worktree = entry.split("\t")
            # Checked out elsewhere, or just branched off the base with no work yet.
            if name not in skip and not worktree and [oid] != tip:
                merged.append(name)
        if merged:
            lines.append(f"branches merged into {base}: {listed(merged)}")
    gone = [n for n, _, track in tracks if track == "[gone]" and n != current]
    if gone:
        lines.append(f"branches whose upstream is gone: {listed(gone)}")
    worktrees = git(top, "worktree", "list", "--porcelain")
    paths = [
        w.removeprefix("worktree ")
        for w in worktrees or []
        if w.startswith("worktree ")
    ]
    dirty = []
    for path in paths:
        if os.path.realpath(path) == os.path.realpath(top) or not os.path.isdir(path):
            continue
        status = git(path, "status", "--porcelain")
        if status:
            dirty.append(f"{path} ({len(status)})")
    if dirty:
        lines.append(f"other worktrees with uncommitted changes: {listed(dirty)}")
    if snapshots:
        lines.append(
            f"{len(snapshots)} agent-guard snapshot ref(s) under {SNAPSHOTS}/; drop them "
            f"with: git for-each-ref --format='delete %(refname)' {SNAPSHOTS} "
            "| git update-ref --stdin"
        )
    if not lines:
        return []
    return [f"Repository warm-up for {top}:", *(f"- {line}" for line in lines)]


def main():
    raw = sys.stdin.buffer.read()
    target = os.environ.get("CLAUDE_ENV_FILE")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f'export PATH={shlex.quote(BIN)}:"$PATH"\n')
    try:
        payload = json.loads(raw)
    except ValueError:
        return 0
    if not isinstance(payload, dict) or payload.get("source") == "compact":
        return 0
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not os.path.isdir(cwd):
        return 0
    lines = report(cwd)
    if lines:
        text = "\n".join(lines)
        print(
            json.dumps(
                {
                    "systemMessage": text,
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": text
                        + "\nMention these to the user when relevant; do not clean any "
                        "of them up unless the user asks.",
                    },
                }
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
