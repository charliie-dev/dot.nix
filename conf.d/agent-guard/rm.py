"""Agent-only `rm`: recursive removals move to ~/.Trash/agent-trash-<timestamp>/.

Put first on PATH only inside agent shells (agent-guard session-start). Non-recursive
calls, and recursive ones on scratch or regenerable paths, run the real /bin/rm.
Everything else is moved under ~/.Trash/agent-trash-<timestamp>/<absolute path>, so
the user empties it with the rest of the Trash. A failed move never falls back to
deleting. Callers that run /bin/rm directly bypass this on purpose.
"""

import errno
import os
import sys
from datetime import datetime

REAL_RM = "/bin/rm"
HOME = os.environ.get("HOME", "")
TRASH = os.path.join(HOME, ".Trash")
REGENERABLE = {"node_modules", ".venv", "target", "__pycache__"}
SCRATCH_PREFIXES = ("/tmp/claude", "/private/tmp/claude")
REFUSED = {
    "/",
    "/Users",
    "/System",
    "/Library",
    "/Applications",
    "/private",
    "/usr",
    "/bin",
    "/sbin",
    "/etc",
    "/var",
    "/opt",
    "/nix",
    HOME,
    TRASH,
}


def parse(argv):
    """(recursive, force, verbose, options as given, operands) for BSD/GNU rm flags."""
    recursive = force = verbose = False
    options, operands = [], []
    ended = False
    for arg in argv:
        if ended or arg == "-" or not arg.startswith("-"):
            operands.append(arg)
            continue
        if arg == "--":
            ended = True
            continue
        options.append(arg)
        if arg.startswith("--"):
            recursive |= arg == "--recursive"
            force |= arg == "--force"
            verbose |= arg == "--verbose"
        else:
            recursive |= "r" in arg or "R" in arg
            force |= "f" in arg
            verbose |= "v" in arg
    return recursive, force, verbose, options, operands


def scratch_roots():
    roots = list(SCRATCH_PREFIXES)
    temp = os.environ.get("TMPDIR")
    if temp:
        roots.append(os.path.realpath(temp))
        roots.append(os.path.abspath(temp))
    return [r.rstrip("/") for r in roots if r]


def exempt(path):
    """Scratch, regenerable and already-trashed paths are removed for real."""
    real = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
    for candidate in {path, real}:
        if any(
            candidate == r or candidate.startswith(r + "/") for r in scratch_roots()
        ):
            return True
        if candidate.startswith(TRASH + "/"):
            return True
        if REGENERABLE & set(candidate.split("/")):
            return True
    return False


def trash_root():
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    base = os.path.join(TRASH, f"agent-trash-{stamp}")
    candidate, suffix = base, 1
    while os.path.lexists(candidate):
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def move(path, root, verbose, force):
    if not os.path.lexists(path):
        # An earlier operand moved an ancestor (rm -rf a a/b), so this one is already
        # in the Trash; report it the way rm reports a missing operand.
        if not force:
            print(f"rm: {path}: No such file or directory", file=sys.stderr)
        return force
    destination = root + path
    try:
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        os.rename(path, destination)
    except OSError as error:
        reason = (
            "it is on another volume" if error.errno == errno.EXDEV else error.strerror
        )
        print(
            f"rm: {path} was not removed: moving it to the Trash failed ({reason}). "
            "Nothing was deleted; ask the user how to proceed.",
            file=sys.stderr,
        )
        return False
    if verbose:
        print(f"{path} -> {destination}")
    print(f"rm: moved {path} to {destination}", file=sys.stderr)
    return True


def main(argv):
    recursive, force, verbose, options, operands = parse(argv)
    if not recursive:
        os.execv(REAL_RM, [REAL_RM, *argv])
    real, trashed, status = [], [], 0
    for operand in operands:
        path = os.path.normpath(os.path.abspath(operand))
        if path in REFUSED:
            print(f"rm: refusing to remove {path}", file=sys.stderr)
            status = 1
        elif not os.path.lexists(path) or exempt(path):
            real.append(operand)
        else:
            trashed.append(path)
    if trashed:
        root = trash_root()
        for path in trashed:
            if not move(path, root, verbose, force):
                status = 1
    if real:
        result = os.spawnv(os.P_WAIT, REAL_RM, [REAL_RM, *options, "--", *real])
        status = status or result
    elif not operands and not force:
        os.execv(REAL_RM, [REAL_RM, *argv])
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
