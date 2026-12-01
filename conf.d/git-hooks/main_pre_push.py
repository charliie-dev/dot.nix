"""pre-push: main and master move only by merges.

A push that updates refs/heads/main or refs/heads/master on any remote passes only
when every commit it adds along the branch's first-parent line is a merge commit: a
local `git merge --no-ff <branch>`, or a merge made on GitHub and pulled. Commits made
directly on main, fast-forward merges, deleting the branch and rewriting it (force
push) are refused. Creating the branch on a remote that does not have it yet (a new
repository's first push) passes, and so do commits already on another remote's main
or master (syncing a fork from upstream, mirroring to a second remote).

Scope: one client-side hook. `git push --no-verify`, a remote API, or another clone
without this hook skip it; branch protection on the server is the hard guarantee.
Any git failure refuses the push.
"""

import subprocess
import sys

PROTECTED = {"refs/heads/main", "refs/heads/master"}
LISTED = 5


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
    published = git(
        "for-each-ref",
        "--format=%(refname)",
        "refs/remotes/*/main",
        "refs/remotes/*/master",
    )
    if published.returncode != 0:
        raise Refused("cannot list the other remotes' main and master")
    others = [
        ref
        for ref in published.stdout.splitlines()
        if not ref.startswith(f"refs/remotes/{remote}/")
    ]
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
