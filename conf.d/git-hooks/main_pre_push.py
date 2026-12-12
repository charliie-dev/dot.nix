"""pre-push: main and master move only by merges.

A push that updates refs/heads/main or refs/heads/master on any remote passes only
when every commit it adds along the branch's first-parent line is a merge commit: a
local `git merge --no-ff <branch>`, or a merge made on GitHub and pulled. Commits made
directly on main, fast-forward merges, deleting the branch and rewriting it (force
push) are refused. Creating the branch on a remote that does not have it yet (a new
repository's first push) passes, and so do commits already on the main or master of a
remote the user syncs from: `upstream` by default, or the remotes listed with
`git config --add main-pre-push.syncFrom <remote>` (an empty value lists none). That
covers syncing a fork from upstream, and mirroring (list the source, e.g. origin, in the
mirror clone). Any other remote's main is not trusted: a contributor's fork main, or a
direct commit first pushed to a brand-new remote, still needs a merge.

A sync remote counts only when `remote.<name>.url` is set in git config: a
`refs/remotes/upstream/main` written by hand (`git update-ref`) with no such remote is
ignored, so the commits it points at still need a merge.

Not covered: an agent that adds a remote named upstream (or edits main-pre-push.syncFrom)
and pushes a direct commit there first; agent-guard does not ask for `git remote add`.
Nor a local ref rewrite of a sync remote that does exist (`git update-ref
refs/remotes/upstream/main HEAD` in a clone that has upstream): the hook trusts the
remote-tracking ref as the last fetch left it and does not ask the remote.

Scope: one client-side hook. `git push --no-verify`, a remote API, or another clone
without this hook skip it; branch protection on the server is the hard guarantee.
Any git failure refuses the push.
"""

import subprocess
import sys

PROTECTED = {"refs/heads/main", "refs/heads/master"}
LISTED = 5
# Remotes whose main/master commits count as already reviewed when unset in git config.
DEFAULT_SYNC = ("upstream",)


class Refused(Exception):
    pass


def git(*args):
    try:
        result = subprocess.run(
            ["git", *args], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Refused(f"git {args[0]} failed ({type(error).__name__})") from error
    return result


def zero(oid):
    return set(oid) == {"0"}


def configured_remote(name):
    """A remote with a URL in git config; a bare refs/remotes/<name>/ written with
    `git update-ref` and no remote behind it does not count."""
    found = git("config", "--get", f"remote.{name}.url")
    if found.returncode not in (0, 1):
        raise Refused(f"cannot read remote.{name}.url")
    return found.returncode == 0 and bool(found.stdout.strip())


def sync_refs(remote):
    """main/master of the remotes the user syncs from, other than the one pushed to."""
    configured = git("config", "--get-all", "main-pre-push.syncFrom")
    if configured.returncode == 1:
        sources = list(DEFAULT_SYNC)
    elif configured.returncode == 0:
        sources = [name for name in configured.stdout.splitlines() if name]
    else:
        raise Refused("cannot read main-pre-push.syncFrom")
    patterns = [
        f"refs/remotes/{name}/{branch}"
        for name in sources
        if name != remote and configured_remote(name)
        for branch in ("main", "master")
    ]
    if not patterns:
        return []
    published = git("for-each-ref", "--format=%(refname)", *patterns)
    if published.returncode != 0:
        raise Refused("cannot list the sync remotes' main and master")
    return published.stdout.splitlines()


def check(remote, local_ref, local_oid, remote_ref, remote_oid):
    branch = remote_ref.removeprefix("refs/heads/")
    if zero(local_oid):
        raise Refused(f"deleting {branch} on {remote}")
    if zero(remote_oid):
        return
    if git("cat-file", "-e", f"{remote_oid}^{{commit}}").returncode != 0:
        raise Refused(
            f"{remote}/{branch} has commits this clone does not have; fetch and merge "
            "them first"
        )
    ancestor = git("merge-base", "--is-ancestor", remote_oid, local_oid).returncode
    if ancestor == 1:
        raise Refused(f"the push rewrites {remote}/{branch} (force push)")
    if ancestor != 0:
        raise Refused(f"cannot compare {local_ref} with {remote}/{branch}")
    others = sync_refs(remote)
    direct = git(
        "rev-list",
        "--first-parent",
        "--no-merges",
        "--format=%h %s",
        "--no-commit-header",
        f"{remote_oid}..{local_oid}",
        *(["--not", *others] if others else []),
    )
    if direct.returncode != 0:
        raise Refused(f"cannot list the commits pushed to {remote}/{branch}")
    commits = direct.stdout.splitlines()
    if commits:
        shown = "\n  ".join(commits[:LISTED])
        more = f"\n  (+{len(commits) - LISTED} more)" if len(commits) > LISTED else ""
        raise Refused(
            f"{len(commits)} commit(s) would land on {branch} without a merge:\n  "
            f"{shown}{more}"
        )


def main():
    remote = sys.argv[1] if len(sys.argv) > 1 else "remote"
    refused = []
    for line in sys.stdin:
        fields = line.split()
        if not fields:
            continue
        if len(fields) != 4:
            refused.append(f"unexpected pre-push input: {line.strip()}")
            continue
        if fields[2] not in PROTECTED:
            continue
        try:
            check(remote, *fields)
        except Refused as error:
            refused.append(str(error))
    if not refused:
        return 0
    print("main-pre-push: push refused:", file=sys.stderr)
    for reason in refused:
        print(f"- {reason}", file=sys.stderr)
    print(
        "Put the work on a branch and merge it: open a pull request and merge it on "
        "GitHub, or run `git merge --no-ff <branch>` on main and push that merge. "
        "Only a person may override with `git push --no-verify`.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
