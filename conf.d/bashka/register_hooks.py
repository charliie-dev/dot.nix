"""Atomic merge of only the home-manager-owned Claude Code hooks.

home-manager activation runs `install` on every Darwin switch; on other hosts it
manages only PreToolUse and runs only by hand.
"""

import argparse
import copy
import functools
import json
import os
import re
import shlex
import stat
import sys
import tempfile
from collections import namedtuple
from pathlib import Path, PurePosixPath

HANDLER = "@handler@"
FAILURE_HANDLER = "@failureHandler@"
PRECOMPACT = "@precompact@"
SETTINGS = "@settings@"
ENABLED = "@enabled@"
# Events left alone in this run; --without-guard adds PreToolUse.
SKIPPED = set()
UPDATED = "Claude hooks updated in {}; restart cc/gb to load them."
SHELL_PUNCTUATION = "();<>|&`"
SHORT_OPTIONS = re.compile(r"-[A-Za-z]+")
MAX_SCRIPT_DEPTH = 4
# Longer commands are only whitespace-split: shlex slows down sharply on large input.
SPLIT_LIMIT = 65536
CLOSERS = (")", "`")
COMMAND_SUBSTITUTION = re.compile(r"\$\((.*)\)|`(.*)`", re.DOTALL)
HK_VALUE_FLAGS = ("--cd", "-j", "--jobs", "-p", "--profile", "--format")
HK_VALUE_PREFIXES = tuple(
    flag + "=" for flag in HK_VALUE_FLAGS if flag.startswith("--")
)
HK_SUBCOMMAND = ("agent", "stop-hook")
# Not a shell word: words() puts it before each -c script's words.
SCRIPT_BREAK = "\0"

# Runs hk's Stop hook only under a directory (physical path) with hk.pkl or
# .config/hk.pkl, so other directories exit 0.
STOP_LOOP = (
    "while :; do "
    'if [ -f "$d/hk.pkl" ] || [ -f "$d/.config/hk.pkl" ]; then '
    "exec hk agent stop-hook --target claude-code --timeout 570; fi; "
    '[ "$d" = / ] && exit 0; d=$(dirname "$d") || exit 0; done\''
)
STOP_COMMAND = (
    "sh -c 'd=$(pwd -P 2>/dev/null); case $d in /*) ;; *) exit 0;; esac; " + STOP_LOOP
)
HAND_STOP_COMMAND = (
    "sh -c 'd=$PWD; while :; do "
    'if [ -f "$d/hk.pkl" ] || [ -f "$d/.config/hk.pkl" ]; then '
    "exec hk agent stop-hook --target claude-code --timeout 570; fi; "
    '[ "$d" = / ] && exit 0; d=$(dirname "$d"); done\''
)

# marker(command): true when a command runs this hook; accepted: the forms `install`
# upgrades in place and `remove` deletes (expected first). Any other form, or an
# accepted one under another event or matcher, is a conflict.
Managed = namedtuple("Managed", "event matcher marker accepted")


class Conflict(Exception):
    pass


class Invalid(Conflict):
    """Malformed settings; nothing is merged."""


def managed():
    return [
        spec
        for spec in all_managed()
        if spec.event in ENABLED and spec.event not in SKIPPED
    ]


def path_marker(path):
    """The last two path components, so ~, $HOME or ~/.claude spellings still match."""
    tail = PurePosixPath(path).parts[-2:]
    return lambda command: any(
        PurePosixPath(word).parts[-2:] == tail for word in words(command)
    )


def runs_hk_stop_hook(command):
    """An hk executable whose subcommand words are `agent stop-hook`."""
    found = list(words(command))
    count = len(found)
    separators = top_level_separators(found)
    # target[i]: the first index at or after i holding `agent`, `stop-hook` or a command
    # separator. A value-taking flag's value, however it is spelled (`$(…)/web`,
    # `${X:-$(pwd)}`), runs up to there. skip[i]: the first index at or after i that is
    # not an option, a value or a closer. One backward pass builds both, so it is linear.
    target = [count] * (count + 1)
    skip = [count] * (count + 1)
    for index in range(count - 1, -1, -1):
        word = found[index]
        if word in HK_SUBCOMMAND or index in separators:
            target[index] = index
        else:
            target[index] = target[index + 1]
        if takes_value(word):
            skip[index] = target[index + 1]
        elif word.startswith("-") or word in CLOSERS:
            skip[index] = skip[index + 1]
        else:
            skip[index] = index
    for index, word in enumerate(found):
        rest = skip[index + 1]
        if (
            PurePosixPath(word).name == "hk"
            and rest < count
            and found[rest] == "agent"
            and skip[rest + 1] < count
            and found[skip[rest + 1]] == "stop-hook"
        ):
            return True
    return False


def takes_value(word):
    """An hk flag whose value follows it, or is attached as `--flag=value`."""
    return word in HK_VALUE_FLAGS or word.startswith(HK_VALUE_PREFIXES)


def top_level_separators(found):
    """Indices of words that end a simple command: a `;`, `&` or `|` outside every
    `(…)`, `$(…)` and backtick group, or a script boundary from words()."""
    separators = set()
    depth = 0
    in_backticks = False
    for index, word in enumerate(found):
        if word == SCRIPT_BREAK:
            depth, in_backticks = 0, False
            separators.add(index)
            continue
        if not word or any(character not in SHELL_PUNCTUATION for character in word):
            continue
        for character in word:
            if character == "(":
                depth += 1
            elif character == ")":
                depth = max(depth - 1, 0)
            elif character == "`":
                in_backticks = not in_backticks
        if depth == 0 and not in_backticks and any(c in ";&|" for c in word):
            separators.add(index)
    return separators


@functools.cache
def words(command, depth=0):
    """Shell words of a command, then SCRIPT_BREAK and the words of each `-c` script
    argument, up to MAX_SCRIPT_DEPTH levels."""
    found = []
    for word in split(command):
        # A quoted `"$(…)"` or `` `…` `` word is one shell word; read its command in
        # place between `(` and `)`, so `"$(command -v hk)" agent …` matches.
        substituted = COMMAND_SUBSTITUTION.fullmatch(word)
        if substituted:
            inner = next(group for group in substituted.groups() if group is not None)
            found.extend(["(", *split(inner), ")"])
        else:
            found.append(word)
    nested = []
    if depth < MAX_SCRIPT_DEPTH:
        for script in scripts(found):
            # A break keeps a script's words apart from the words around it.
            nested.extend([SCRIPT_BREAK, *words(script, depth + 1)])
    return tuple(found + nested)


def scripts(found):
    """The script operand after each `-c`-style flag, skipping `--` and other options."""
    # operand[i]: the first index at or after i whose word is not an option.
    operand = [len(found)] * (len(found) + 1)
    for index in range(len(found) - 1, -1, -1):
        if found[index].startswith("-"):
            operand[index] = operand[index + 1]
        else:
            operand[index] = index
    seen = set()
    for index, word in enumerate(found):
        rest = operand[index + 1]
        if is_script_flag(word) and rest < len(found) and rest not in seen:
            seen.add(rest)
            yield found[rest]


def is_script_flag(word):
    """A short-option cluster with `c` in it (`-c`, `-ec`, `-ce`, `-lc`), checked in
    linear time: a regex with `c` between two `[A-Za-z]*` backtracks quadratically."""
    return SHORT_OPTIONS.fullmatch(word) is not None and "c" in word


def split(text):
    if len(text) > SPLIT_LIMIT:
        return text.split()
    lexer = shlex.shlex(text, posix=True, punctuation_chars=SHELL_PUNCTUATION)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        return text.split()


def all_managed():
    # onFailure "block" (Claude Code >= 2.1.295) turns a crash, start failure or host
    # timeout into a deny instead of failing open. Grok ignores the key and fails open.
    guard = {"type": "command", "command": shlex.quote(HANDLER), "timeout": 10}
    failure = {"type": "command", "command": shlex.quote(FAILURE_HANDLER), "timeout": 5}
    compact = {
        "type": "command",
        "command": "bash " + shlex.quote(PRECOMPACT),
        "timeout": 5,
    }
    stop = {"type": "command", "command": STOP_COMMAND, "timeout": 600}
    return [
        Managed(
            "PreToolUse",
            "Bash",
            path_marker(HANDLER),
            ({**guard, "onFailure": "block"}, guard),
        ),
        Managed("PostToolUseFailure", "Bash", path_marker(FAILURE_HANDLER), (failure,)),
        # The second form is the hand registration that predates home-manager.
        Managed(
            "PreCompact",
            "*",
            path_marker(PRECOMPACT),
            (compact, {**compact, "command": "bash '" + PRECOMPACT + "'"}),
        ),
        # The second form is what `hk agent hooks --target claude-code` prints; the
        # third is the earlier hand-written `sh -c` wrapper.
        Managed(
            "Stop",
            None,
            runs_hk_stop_hook,
            (
                stop,
                {
                    **stop,
                    "command": "hk agent stop-hook --target claude-code --timeout 570",
                },
                {**stop, "command": HAND_STOP_COMMAND},
            ),
        ),
    ]


def invalid_constant(_value):
    raise Invalid("non-JSON numeric constant")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Invalid("duplicate JSON keys")
        result[key] = value
    return result


def plan(original, action):
    """Merge every managed hook that does not conflict; return the result and conflicts."""
    # words() caches every command (and nested script) of this run without a size
    # bound, so each is split once for all managed hooks; drop the cache afterwards.
    try:
        return plan_uncached(original, action)
    finally:
        words.cache_clear()


def plan_uncached(original, action):
    if not isinstance(original, dict):
        raise Invalid("settings must be a JSON object")
    result = copy.deepcopy(original)
    hooks = result.get("hooks", {})
    if not isinstance(hooks, dict):
        raise Invalid("hooks must be an object")
    validate(hooks)
    # Check every managed hook before changing any: a conflicting hook is left as it is
    # and reported, while the others are still merged.
    # Each managed hook has its own event, so indices found here stay valid below.
    found = []
    conflicts = []
    for spec in managed():
        try:
            matches = own_hooks(hooks, spec)
            if len(matches) > 1:
                raise Conflict(f"duplicate {spec.event} hooks")
        except Conflict as error:
            conflicts.append(str(error))
            continue
        found.append((spec, matches))
    removed = False
    for spec, matches in found:
        if action == "install":
            install(hooks, spec, matches)
            result["hooks"] = hooks
        elif matches:
            remove(hooks, spec.event, matches[0])
            removed = True
    if removed and not hooks:
        del result["hooks"]
    return result, conflicts


def install(hooks, spec, matches):
    expected = dict(spec.accepted[0])
    if matches:
        group_index, hook_index = matches[0]
        hooks[spec.event][group_index]["hooks"][hook_index] = expected
        return
    group = {} if spec.matcher is None else {"matcher": spec.matcher}
    group["hooks"] = [expected]
    hooks.setdefault(spec.event, []).append(group)


def remove(hooks, event, match):
    group_index, hook_index = match
    groups = hooks[event]
    del groups[group_index]["hooks"][hook_index]
    if not groups[group_index]["hooks"]:
        del groups[group_index]
    if not groups:
        del hooks[event]


def validate(hooks):
    """Raise Invalid for the first malformed group or entry, before any conflict check."""
    for groups in hooks.values():
        if not isinstance(groups, list):
            raise Invalid("hook event groups must be arrays")
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                raise Invalid("invalid hook group")
            for hook in group["hooks"]:
                if not isinstance(hook, dict):
                    raise Invalid("invalid hook entry")
                if not isinstance(hook.get("command", ""), str):
                    raise Invalid("invalid hook command")


def own_hooks(hooks, spec):
    """Positions of this spec's hooks; validate() has already checked the structure."""
    matches = []
    for event, groups in hooks.items():
        for index, group in enumerate(groups):
            check_group(event, index, group, spec, matches)
    return matches


def check_group(event, index, group, spec, matches):
    for hook_index, hook in enumerate(group["hooks"]):
        if not spec.marker(hook.get("command", "")):
            continue
        if (
            hook not in spec.accepted
            or event != spec.event
            or group.get("matcher") != spec.matcher
        ):
            raise Conflict(
                f"conflicting {spec.event} registration; reconcile it manually"
            )
        matches.append((index, hook_index))


def identity(info):
    return (
        info.st_dev,
        info.st_ino,
        info.st_uid,
        info.st_gid,
        info.st_mode,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def check_file(info):
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
    ):
        raise Conflict("settings must be a single-link regular file owned by this user")
    if info.st_mode & 0o022:
        raise Conflict("settings must not be writable by other users")


def snapshot(path):
    try:
        before = path.lstat()
    except FileNotFoundError:
        return None, None
    check_file(before)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as handle:
        opened = os.fstat(handle.fileno())
        check_file(opened)
        if identity(before) != identity(opened):
            raise Conflict("settings changed while opening")
        data = handle.read()
        if identity(opened) != identity(os.fstat(handle.fileno())):
            raise Conflict("settings changed while reading")
    return opened, data


def parent_info(path):
    parent = path.parent
    info = parent.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o022
    ):
        raise Conflict(
            "settings directory must be owned by this user and not writable by others"
        )
    if parent.resolve() != parent:
        raise Conflict("settings directory must not contain symlinks")
    return info


def unchanged(path, parent, before, data):
    current_parent = parent_info(path)
    if (current_parent.st_dev, current_parent.st_ino) != (parent.st_dev, parent.st_ino):
        raise Conflict("settings directory changed")
    current, current_data = snapshot(path)
    if (identity(current) if current else None) != (
        identity(before) if before else None
    ) or current_data != data:
        raise Conflict("concurrent settings modification; no replacement made")


def update(path, action):
    parent = parent_info(path)
    before, data = snapshot(path)
    original = (
        {}
        if data is None
        else json.loads(
            data, object_pairs_hook=unique_object, parse_constant=invalid_constant
        )
    )
    result, conflicts = plan(original, action)
    changed = result != original
    if changed:
        try:
            write(path, parent, before, data, result)
        except Conflict as error:
            raise Conflict("; ".join([str(error), *conflicts])) from error
        except OSError as error:
            # OSError messages can contain settings paths; name only the failure.
            detail = ["settings write failed", *conflicts]
            raise Conflict("; ".join(detail)) from error
        except ValueError as error:
            detail = ["settings cannot be re-encoded", *conflicts]
            raise Conflict("; ".join(detail)) from error
    if conflicts:
        updated = "; the other hooks were updated" if changed else ""
        error = Conflict("; ".join(conflicts) + updated)
        error.updated = changed
        raise error
    return changed


def write(path, parent, before, data, result):
    encoded = (
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    temp_dir = os.environ.get("TMPDIR")
    if not temp_dir or not os.path.isabs(temp_dir):
        raise Conflict("set TMPDIR to an absolute directory on the settings filesystem")
    descriptor, temporary = tempfile.mkstemp(prefix="bashka-settings-", dir=temp_dir)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            if os.fstat(handle.fileno()).st_dev != parent.st_dev:
                raise Conflict(
                    "TMPDIR and settings must share a filesystem for atomic replacement"
                )
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
            if before and os.fstat(handle.fileno()).st_gid != before.st_gid:
                os.fchown(handle.fileno(), before.st_uid, before.st_gid)
            os.fchmod(
                handle.fileno(), stat.S_IMODE(before.st_mode) if before else 0o600
            )
        unchanged(path, parent, before, data)
        if before is None:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(
        description="Install or remove the home-manager-owned Claude Code hooks. "
        "home-manager activation runs install on every Darwin switch; by hand, stop "
        "settings editors and cc/gb first. Never prints settings values."
    )
    parser.add_argument("action", choices=("install", "remove"))
    parser.add_argument(
        "--settings-idle",
        required=True,
        action="store_true",
        help="acknowledge that settings are replaced without a lock: a concurrent "
        "write is detected only up to the last check (activation always passes this)",
    )
    parser.add_argument(
        "--quiet", action="store_true", help="do not print 'Claude hooks unchanged.'"
    )
    parser.add_argument(
        "--without-guard",
        action="store_true",
        help="leave the PreToolUse guard alone (its Bashka binary is not installed yet)",
    )
    args = parser.parse_args()
    if args.without_guard:
        SKIPPED.add("PreToolUse")
    try:
        changed = update(Path(SETTINGS), args.action)
    except (Conflict, OSError, ValueError, RecursionError) as error:
        # OSError and decoder messages can contain settings content or paths.
        detail = (
            str(error)
            if isinstance(error, Conflict)
            else "settings IO or JSON validation failed"
        )
        if getattr(error, "updated", False):
            print(UPDATED.format(SETTINGS))
        print("Claude hook registration stopped: " + detail, file=sys.stderr)
        return 1
    if changed:
        print(UPDATED.format(SETTINGS))
    elif not args.quiet:
        print("Claude hooks unchanged.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
