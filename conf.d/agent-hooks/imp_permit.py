"""Issue a one-time permit for imp-permit-gate: the user allows one Contract-weakening edit.

  imp-permit --session SESSION_ID --repo REPO_ROOT TARGET [--minutes N]

TARGET is a Contract id (docs/contract/<id>.md) or .imp.toml. The permit is bound to the
Claude Code session, the repository's real path and the target, expires after N minutes
(default IMP_PERMIT_MINUTES or 30), and is deleted by the gate when used. The deny message of
imp-permit-gate prints the exact command. agent-guard asks before an agent runs this.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="imp-permit", description=__doc__.split("\n", 1)[0]
    )
    ap.add_argument("--session", required=True)
    ap.add_argument("--repo", required=True)
    ap.add_argument("target")
    ap.add_argument(
        "--minutes", type=int, default=int(os.environ.get("IMP_PERMIT_MINUTES") or 30)
    )
    args = ap.parse_args(argv)
    root = os.path.realpath(os.path.expanduser(args.repo))
    if not (Path(root) / ".imp.toml").is_file():
        print(f"imp-permit: {root} has no .imp.toml", file=sys.stderr)
        return 2
    if args.target != ".imp.toml" and not _ID_RE.fullmatch(args.target):
        print(
            f"imp-permit: target must be a Contract id or .imp.toml: {args.target!r}",
            file=sys.stderr,
        )
        return 2
    if not args.session or not 1 <= args.minutes <= 24 * 60:
        print(
            "imp-permit: --session must be set and --minutes between 1 and 1440",
            file=sys.stderr,
        )
        return 2
    state = Path(
        os.environ.get("IMP_PERMIT_STATE_DIR")
        or os.path.expanduser("~/.local/state/agent-hooks")
    )
    d = state / "imp-permits"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = hashlib.sha256(f"{args.session}\0{root}\0{args.target}".encode()).hexdigest()[
        :32
    ]
    now = time.time()
    permit = {
        "session": args.session,
        "root": root,
        "target": args.target,
        "issued": now,
        "expires": now + args.minutes * 60,
    }
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".permit.")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(permit, f)
    os.replace(tmp, d / f"{key}.json")
    print(
        f"imp-permit: {args.target} in {root} may be loosened once by session {args.session} "
        f"within {args.minutes} minutes"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
