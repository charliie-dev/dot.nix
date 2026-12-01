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
# A target with one of these names is regenerable; so is anything inside the
# unambiguous ones. "target" counts only as the target itself, since a project can
# have a real directory of that name with sources below it.
REGENERABLE = {"node_modules", ".venv", "target", "__pycache__"}
GENERATED_ANCESTORS = {"node_modules", ".venv", "__pycache__"}
# Prefixes, not directories: /tmp/claude-501/… is scratch as well.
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


def exempt(path, follow):
    """Scratch, regenerable and already-trashed paths are removed for real.

    Only the resolved location counts (parent symlinks followed, the operand itself
    kept), so a link in scratch or node_modules that points into a project does not
    make the project deletable. With a trailing slash (follow) rm follows a symlink
    operand too, so the whole path is resolved.
    """
    if follow:
        real = os.path.realpath(path)
    else:
        real = os.path.join(
            os.path.realpath(os.path.dirname(path)), os.path.basename(path)
        )
    if real.startswith(SCRATCH_PREFIXES):
        return True
    temp = os.environ.get("TMPDIR")
    if temp:
        root = os.path.realpath(temp).rstrip("/")
        if real == root or real.startswith(root + "/"):
            return True
    if real.startswith(os.path.realpath(TRASH) + "/"):
        return True
    parts = real.split("/")
    return parts[-1] in REGENERABLE or bool(GENERATED_ANCESTORS & set(parts[:-1]))


def trash_root():
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    base = os.path.join(TRASH, f"agent-trash-{stamp}")
    candidate, suffix = base, 1
    while os.path.lexists(candidate):
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def move(path, root, verbose, force, moved):
    if any(path.startswith(ancestor + "/") for ancestor in moved):
        # An earlier operand moved an ancestor (rm -r a a/b), so this one is already in
        # the Trash with it, as rm would have removed it.
        return True
    if not os.path.lexists(path):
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
        if not operand:
            # abspath("") is the working directory; rm itself only reports an empty
            # operand (rm -rf "$UNSET" in a script).
            real.append(operand)
            continue
        path = os.path.normpath(os.path.abspath(operand))
        if os.path.basename(operand.rstrip("/")) in {".", ".."}:
            # rm refuses a last component of . or ..; normpath would turn it into the
            # working directory or its parent.
            print(f'rm: "." and ".." may not be removed: {operand}', file=sys.stderr)
            status = 1
        elif path in REFUSED:
            print(f"rm: refusing to remove {path}", file=sys.stderr)
            status = 1
        elif not os.path.lexists(path) or exempt(path, operand.endswith("/")):
            real.append(operand)
        else:
            trashed.append(path)
    if trashed:
        root, moved = trash_root(), []
        # Ancestors first, so a descendant operand is skipped instead of colliding.
        for path in sorted(trashed, key=lambda p: p.count("/")):
            if move(path, root, verbose, force, moved):
                moved.append(path)
            else:
                status = 1
    if real:
        result = os.spawnv(os.P_WAIT, REAL_RM, [REAL_RM, *options, "--", *real])
        status = status or result
    elif not operands and not force:
        os.execv(REAL_RM, [REAL_RM, *argv])
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
