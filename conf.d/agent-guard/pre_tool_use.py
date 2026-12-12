"""Ask before risky agent shell and MCP calls; snapshot git work before it is discarded.

Threat model: an honest agent that drifts while permissions run in bypass mode. Only
static words in the visible command are classified; an unrecognised form passes
unless the decision depends on it (then it asks). Not a shell interpreter, and no
defence against deliberate evasion: absolute /bin paths, scripts written to disk and
run later, other languages, aliases and dynamic executables are out of scope.
Bashka's own PreToolUse hook still denies unparseable commands and installer
pipelines; this hook stays silent on syntax it cannot parse.

Human-controlled switches (Claude settings.json/settings.local.json in the config dir or
any .claude dir, <config>/hooks/, the global state file .claude.json, ~/.local/state/
agent-hooks and read-image-shrink): a write asks. The state file is
$CLAUDE_CONFIG_DIR/.claude.json when that is set, else $HOME/.claude.json (where Claude
Code keeps it then) and ~/.claude/.claude.json. Write/Edit paths are normalised as the
tools do (leading `~`/`~/` with HOME, relative to the payload cwd, lexical normpath; same
rule as imp_permit_gate.tool_path). Every component compares case-folded, since APFS
ignores case. Bash writes are redirects (also on `exec 3> f`, `exec >f` and a command
named at run time), in-place editors, WRITE_ANY operands and copy destinations;
cp/mv/install/ln/rsync into a directory count the names they create there, and a
cp/rsync source ending in / or /. copies unknown names, which count as settings.json.
A cp/mv/install/ln source known only at run time counts as settings.json too, unless its
last component is spelled out (`$O/HEAD` creates HEAD); a variable that word-splits into
extra operands is deliberate evasion, out of scope.
Not covered: recursive copies of a directory whose own name lands it on a switch
(`cp -r tpl/.claude repo/`), writes from other languages or scripts. A read-write open
(`exec 3<> f`) does not parse in tree-sitter-bash, so it is Bashka's parse-failure deny,
not an ask here.

imp-permit: any word naming imp-permit, imp_permit(.py) or imp-permits asks
(case-insensitive, after quote removal and brace expansion; the gate's own
imp_permit_gate* files excepted), wherever it stands. A glob that may expand to one of
them with at least three literal characters besides a .py suffix (`imp-p????t`,
`i*-p*t`, `imp*`) asks by position: it passes only as an argument of a read or list tool
(READ_TOOLS: ls, tree, stat, file, du, wc, cat, head, tail, grep/egrep/fgrep, rg, fd,
find) named bare (not `./cat`, not behind an assignment or wrapper such as `PATH=. cat`
or `env … cat`), that uses no run-a-program option (find -exec/-ok, fd -x/-X, rg
--pre), sits in no $(…) or <(…) and holds none in that argument (`ls $(imp-p????t …)`
runs it), writes to no file but /dev/null, duplicates onto no fd but 1 and 2, and pipes
only into READ_TOOLS or text filters (sort without -o, uniq with at most one operand,
cut, tr, column, nl). Everywhere else it asks: command word, operand of
python3/bash/source/., xargs, cp/mv/tee/redirect targets, for-loop lists, -c code,
heredocs, and arguments of every tool not listed (unknown counts as executed). Reading
or listing never issues a permit; `cat imp-p????t > p`, `… >&3`, `| sort -o p` and
`| uniq - p` copy one, so a kept output asks. Globs with fewer literals (`???-??????`,
`i*`), find -regex patterns and names built at run time pass.
"""

import time

STARTED = time.monotonic()

import fnmatch
import json
import os
import posixpath
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import tomllib
from datetime import datetime

PARSER_SITE = "@parserSite@"
TARGETS = "@targets@"
GIT = "@git@"
TOTAL_SECONDS = 8.0
MAX_BYTES = 1024 * 1024
MAX_NESTING = 4
HOME = os.environ.get("HOME", "")
STATE = os.path.join(
    os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local/state"),
    "agent-guard",
)

SHELLS = {"bash", "sh", "dash", "zsh", "ksh"}
WRAPPERS = {
    "env",
    "command",
    "sudo",
    "nohup",
    "time",
    "timeout",
    "nice",
    "stdbuf",
    "exec",
}
WRAPPER_OPERANDS = {
    "env": {"-u", "--unset", "-C", "--chdir"},
    "sudo": {
        "-u",
        "--user",
        "-g",
        "--group",
        "-h",
        "--host",
        "-p",
        "--prompt",
        "-C",
        "-T",
        "-D",
        "--chdir",
    },
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "nice": {"-n", "--adjustment"},
    "stdbuf": {"-i", "-o", "-e"},
}
# The first positional of timeout is the duration, not the command.
POSITIONAL_PREFIX = {"timeout": 1}

SSH_VALUE_OPTIONS = set("BbcDEeFIiJLlmOoPpQRSWw")
SCP_VALUE_OPTIONS = set("cFiJloPS")

READ_PREFIXES = (
    "list",
    "get",
    "read",
    "describe",
    "search",
    "show",
    "view",
    "find",
    "count",
    "status",
    "explain",
    "fetch",
)
READ_VERBS = {
    "list",
    "ls",
    "describe",
    "get",
    "info",
    "show",
    "read",
    "search",
    "view",
    "cat",
    "help",
    "version",
    "explain",
    "plan",
    "validate",
    "output",
    "whoami",
    "status",
    "lookup",
    "print-settings",
}
MUTATE_VERB = re.compile(
    r"(create|delete|update|patch|deploy|apply|destroy|import|remove|add|set|unset|"
    r"reset|start|stop|restart|resize|rollback|enable|disable|attach|detach|move|"
    r"rename|replace|put|insert|modify|terminate|cancel|revoke|grant|purge|undelete|"
    r"restore|upgrade|scale|promote|failover|send|trash|edit|write|upload|ssh|scp|"
    r"reboot|suspend|resume|abandon|rollout|execute|submit|cp|mv|rm|rsync|mb|rb|"
    r"publish|invoke|call|acknowledge|seek)([-_].*)?"
)
AWS_READ_PREFIXES = (
    "describe-",
    "get-",
    "list-",
    "head-",
    "search-",
    "lookup-",
    "batch-get-",
    "validate-",
    "estimate-",
    "simulate-",
    "test-",
    "check-",
    "preview-",
    "detect-",
    "filter-",
    "select-",
    "view-",
)
AWS_READ_OPERATIONS = {"help", "wait", "tail", "ls", "scan", "query", "list", "get"}
AWS_GLOBAL_VALUES = {
    "--profile",
    "--region",
    "--output",
    "--endpoint-url",
    "--query",
    "--cli-input-json",
    "--cli-input-yaml",
    "--color",
    "--ca-bundle",
    "--cli-read-timeout",
    "--cli-connect-timeout",
    "--cli-binary-format",
}
# Secret reads among the aws read operations, asked as credential reads.
AWS_SECRET_OPERATIONS = {"get-secret-value", "get-login-password", "get-session-token"}
TF_WRITE = {"apply", "destroy", "import", "taint", "untaint", "force-unlock", "refresh"}
TF_STATE_WRITE = {"mv", "rm", "push", "replace-provider"}
CLOUD_VERB_FIRST = {"gcloud", "gsutil", "bq", "az", "cf", "gws"}
CLOUD_API = re.compile(
    r"(^|[/@.])(api\.cloudflare\.com|[a-z0-9-]+\.googleapis\.com|"
    r"[a-z0-9.-]*amazonaws\.com|management\.azure\.com)([/:]|$)"
)
CURL_WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CURL_DATA = (
    "-d",
    "--data",
    "--data-raw",
    "--data-binary",
    "--data-urlencode",
    "--json",
    "-F",
    "--form",
    "--form-string",
    "-T",
    "--upload-file",
)

RUNNERS = {"just", "make", "task"}
DEPLOY_ACTIONS = {
    "deploy",
    "release",
    "publish",
    "apply",
    "push",
    "rollout",
    "migrate",
    "install",
    "up",
    "upgrade",
    "provision",
    "destroy",
    "rollback",
}
SCRIPT_RUNNERS = {"npm", "pnpm", "bun", "aube", "yarn"}
PROD_OPTIONS = {
    "--env",
    "--environment",
    "--stage",
    "--target",
    "--profile",
    "--context",
}
PROD_ASSIGNMENT = re.compile(
    r"(.*_)?(ENV|ENVIRONMENT|STAGE|TARGET|PROFILE)", re.IGNORECASE
)

CREDENTIAL_PATHS = [
    "~/.config/gcloud",
    "~/.kube",
    "~/.config/sops-nix",
    "~/.config/age",
    "~/.aws",
    "~/.docker/config.json",
    "~/.netrc",
    "~/.config/gh/hosts.yml",
    "~/.npmrc",
    "~/.pypirc",
    "~/.ssh",
]
# Readable inside the Claude Code sandbox on purpose (sandbox.filesystem.allowRead).
CREDENTIAL_EXCEPTIONS = [
    "~/.ssh/config",
    "~/.ssh/config.d",
    "~/.ssh/override_config",
    "~/.ssh/known_hosts",
    "~/.ssh/id_ed25519.pub",
]
# Human-controlled switches: Claude settings (permissions, hook registration, sandbox)
# and the hooks' off switches. Writing them asks, so an agent cannot widen its own
# limits without the user seeing it.
SETTINGS_NAMES = {"settings.json", "settings.local.json"}
SWITCH_DIRS = ["~/.local/state/agent-hooks", "~/.local/state/read-image-shrink"]
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
WRITE_REDIRECTS = {">", ">>", ">|", "&>", "&>>", "<>"}
# Any operand may be written (rm, chmod, sed -i ...); for these only the destination.
WRITE_ANY = {
    "rm",
    "unlink",
    "touch",
    "truncate",
    "chmod",
    "chown",
    "tee",
    "mv",
    "rmdir",
    "sponge",
}
WRITE_LAST = {"cp", "install", "ln", "rsync"}
# A directory destination receives the sources under their own names.
COPY_INTO_DIRECTORY = {"cp", "mv", "install", "ln", "rsync"}
# A source ending in / (or /.) copies the directory's contents, whose names are unknown.
COPY_CONTENTS = {"cp", "rsync"}
IN_PLACE = {"sed", "perl", "gsed", "yq"}
# Git settings that decide which hooks run, and environment that replaces git config.
HOOK_KEYS = ("core.hookspath", "hook.")
GIT_CONFIG_ENV = (
    "GIT_CONFIG_GLOBAL",
    "GIT_CONFIG_SYSTEM",
    "GIT_CONFIG_NOSYSTEM",
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS",
)
HOOKED = {"push", "commit", "merge", "rebase", "am"}
# Name tokens that mark an MCP tool as changing state even after a read verb
# (find_and_replace, getOrCreateUser).
MCP_WRITE_TOKENS = {
    "create",
    "update",
    "delete",
    "remove",
    "replace",
    "set",
    "write",
    "insert",
    "put",
    "add",
    "upsert",
    "send",
    "apply",
    "run",
    "exec",
    "execute",
    "drop",
    "truncate",
    "modify",
    "patch",
    "post",
    "publish",
    "deploy",
    "move",
    "rename",
    "grant",
    "revoke",
    "kill",
    "stop",
    "start",
    "restart",
    "reset",
    "purge",
    "trash",
}
# Build commands whose --target names a build stage or platform, not an environment.
BUILD_TARGET_COMMANDS = {"docker", "podman", "buildah", "nerdctl", "cargo", "rustup"}

# Remote commands treated as read-only on a prod host; everything else asks.
REMOTE_READ = {
    "cat",
    "ls",
    "head",
    "tail",
    "grep",
    "egrep",
    "fgrep",
    "rg",
    "wc",
    "stat",
    "file",
    "df",
    "du",
    "free",
    "uptime",
    "uname",
    "id",
    "whoami",
    "ps",
    "pgrep",
    "ss",
    "netstat",
    "lsblk",
    "lscpu",
    "lsof",
    "cut",
    "tr",
    "jq",
    "echo",
    "printf",
    "true",
    "false",
    "test",
    "[",
    "which",
    "type",
    "readlink",
    "realpath",
    "basename",
    "dirname",
    "pwd",
    "cd",
    "sleep",
    "sha256sum",
    "sha1sum",
    "md5sum",
    "nproc",
    "getent",
    "dig",
    "nslookup",
    "host",
    "ping",
    "column",
    "diff",
    "cmp",
    "comm",
    "hexdump",
    "od",
    "tac",
    "nl",
    "fold",
    "paste",
    "join",
    "seq",
    "last",
    "w",
    "who",
    "vmstat",
    "iostat",
    "top",
    "set",
    "shopt",
    "exit",
    "return",
    "break",
    "continue",
    "wait",
    "read",
    ":",
    "export",
    "local",
    "declare",
    "typeset",
    "unset",
    "zcat",
    "zgrep",
    "less",
    "more",
    "findmnt",
    "blkid",
    "lsmod",
}
# awk programs that run commands or write through redirects or pipes.
AWK_WRITE = re.compile(r"system\s*\(|\|\s*getline|\b(print|printf)\b[^;}]*[>|]")
# Global options of verb-first cloud CLIs whose next word is a value, not a verb.
CLOUD_VALUE_OPTIONS = {
    "--project",
    "--account",
    "--configuration",
    "--format",
    "--region",
    "--zone",
    "--location",
    "--impersonate-service-account",
    "--billing-project",
    "--verbosity",
    "--flags-file",
    "--filter",
    "--sort-by",
    "--limit",
    "--page-size",
    "--subscription",
    "--resource-group",
    "--output",
    "--query",
    "--name",
    "-g",
    "-o",
    "-n",
    "-l",
}
GIT_CLONE_VALUES = {
    "--branch",
    "--origin",
    "--depth",
    "--config",
    "--reference",
    "--separate-git-dir",
    "--template",
    "--jobs",
    "--filter",
    "--shallow-since",
    "--shallow-exclude",
    "--upload-pack",
    "--server-option",
    "--bundle-uri",
}
GIT_INIT_VALUES = {
    "--template",
    "--separate-git-dir",
    "--object-format",
    "--initial-branch",
    "--shared",
}
RSYNC_SHORT_VALUES = set("efTBM")
RSYNC_LONG_VALUES = {
    "--exclude",
    "--include",
    "--filter",
    "--exclude-from",
    "--include-from",
    "--files-from",
    "--rsh",
    "--rsync-path",
    "--log-file",
    "--log-file-format",
    "--backup-dir",
    "--suffix",
    "--chmod",
    "--chown",
    "--usermap",
    "--groupmap",
    "--partial-dir",
    "--temp-dir",
    "--compare-dest",
    "--copy-dest",
    "--link-dest",
    "--timeout",
    "--contimeout",
    "--port",
    "--address",
    "--bwlimit",
    "--max-size",
    "--min-size",
    "--max-delete",
    "--out-format",
    "--password-file",
    "--info",
    "--debug",
    "--block-size",
    "--remote-option",
    "--sockopts",
    "--modify-window",
    "--skip-compress",
    "--iconv",
    "--checksum-choice",
    "--compress-choice",
    "--compress-level",
    "--max-alloc",
    "--outbuf",
    "--stop-after",
    "--stop-at",
    "--write-batch",
    "--only-write-batch",
    "--read-batch",
    "--protocol",
}
# A -c script that is built at run time, so it cannot be checked.
DYNAMIC = object()


class Decisions:
    def __init__(self):
        self.asks = []
        self.denies = []
        self.discards = []

    def ask(self, reason):
        if reason not in self.asks:
            self.asks.append(reason)

    def deny(self, reason):
        if reason not in self.denies:
            self.denies.append(reason)


def claude_dir():
    configured = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude")
    return os.path.realpath(expand_home(configured))


def claude_state_files():
    """Claude Code's global state file (MCP servers, project trust), case-folded.

    With CLAUDE_CONFIG_DIR set it is <config>/.claude.json; unset, Claude Code keeps it
    at $HOME/.claude.json, outside ~/.claude/, and ~/.claude/.claude.json stays covered
    as before."""
    files = {f"{claude_dir()}/.claude.json".casefold()}
    if not os.environ.get("CLAUDE_CONFIG_DIR") and HOME:
        for home in {posixpath.normpath(HOME), os.path.realpath(HOME)}:
            files.add(posixpath.join(home, ".claude.json").casefold())
    return files


def tool_path(raw, cwd):
    """The path Write/Edit actually write: a leading `~` or `~/` expands with HOME (not
    `~user`, which the tools leave alone), a relative path joins the payload cwd, then a
    purely lexical normpath. Same rule as tool_path in conf.d/agent-hooks/imp_permit_gate.py;
    keep the two in step."""
    if raw == "~" or raw.startswith("~/"):
        raw = os.path.expanduser("~") + raw[1:]
    return posixpath.normpath(posixpath.join(cwd or os.getcwd(), raw))


def human_switch(path):
    """True when an absolute path is a Claude settings file or a hook off switch.

    Symlinks in the parent are followed (~/.claude may link to the config dir). Every
    component compares case-folded: APFS ignores case, so ~/.config/CLAUDE/Settings.json
    and Agent-Hooks/IMP-PERMITS are the real files."""
    if not path or not path.startswith("/"):
        return False
    path = posixpath.normpath(path)
    real = os.path.join(
        os.path.realpath(posixpath.dirname(path)), posixpath.basename(path)
    )
    config = claude_dir().casefold()
    state_files = claude_state_files()
    roots = [expand_home(root).casefold() for root in SWITCH_DIRS]
    for candidate in {path, real}:
        folded = candidate.casefold()
        parent, name = posixpath.split(folded)
        if name in SETTINGS_NAMES and (
            parent == config or posixpath.basename(parent) == ".claude"
        ):
            return True
        # Hook scripts the settings register, and MCP servers and project trust.
        if folded in state_files or folded.startswith(f"{config}/hooks/"):
            return True
        if any(folded == root or folded.startswith(root + "/") for root in roots):
            return True
    return False


def matches(value, patterns):
    return value is not None and any(fnmatch.fnmatchcase(value, p) for p in patterns)


def summary(words, limit=6):
    shown = ["…" if w is None else w for w in words[:limit]]
    text = shlex.join(shown)
    return text if len(words) <= limit else text + " …"


def expand_home(path):
    if path == "~" or path.startswith("~/"):
        return HOME + path[1:]
    return path


def unescape_double(text):
    result, index = [], 0
    while index < len(text):
        if (
            text[index] == "\\"
            and index + 1 < len(text)
            and text[index + 1] in '$`"\\\n'
        ):
            index += 1
            if text[index] == "\n":
                index += 1
                continue
        result.append(text[index])
        index += 1
    return "".join(result)


class Shell:
    """Static view of a Bash command: words per simple command, in source order."""

    def __init__(self, parser, decisions, targets, cwd):
        self.parser = parser
        self.decisions = decisions
        self.targets = targets
        self.cwd = cwd
        self.nesting = 0
        # Directories an earlier command in this call creates (mkdir, git clone/init,
        # git worktree add), so their absence now is expected rather than a failed cd.
        self.created = set()
        # An exported or assigned GIT_DIR/GIT_WORK_TREE earlier in the call.
        self.git_elsewhere = False

    def is_created(self, path):
        return any(path == c or path.startswith(c + "/") for c in self.created)

    def resolve(self, path):
        if path is None or self.cwd is None:
            return None
        return posixpath.normpath(posixpath.join(self.cwd, expand_home(path)))

    # -- parsing -----------------------------------------------------------------

    def parse(self, source):
        data = source.encode("utf-8")
        tree = self.parser.parse(data)
        if tree is None or tree.root_node.has_error:
            return None
        return tree.root_node, data

    def text(self, node, data):
        return data[node.start_byte : node.end_byte].decode("utf-8")

    def literal(self, node, data):
        kind = node.type
        text = self.text(node, data)
        if kind == "word":
            try:
                parts = shlex.split(text.replace("\\\n", ""), comments=False)
            except ValueError:
                return None
            return expand_home(parts[0]) if len(parts) == 1 else None
        if kind == "number":
            return text
        if kind == "raw_string":
            return text[1:-1]
        if kind == "string_content":
            return unescape_double(text)
        if kind in {"string", "concatenation", "command_name"}:
            values = [self.literal(c, data) for c in node.children if c.is_named]
            return None if any(v is None for v in values) else "".join(values)
        if kind in {"simple_expansion", "expansion"} and text in {"$HOME", "${HOME}"}:
            return HOME
        return None

    def static_words(self, root, data):
        """Every static word anywhere in the tree, to resolve loop-variable hosts."""
        found, stack = set(), [root]
        while stack:
            node = stack.pop()
            if node.type in {"word", "raw_string", "string"}:
                value = self.literal(node, data)
                if value is not None:
                    found.add(value)
            stack.extend(node.children)
        return found

    def commands(self, node, data, redirects=()):
        """Yield (words, assignments, redirect nodes) for each simple command in order."""
        kind = node.type
        if kind == "redirected_statement":
            body = node.child_by_field_name("body")
            extra = tuple(c for c in node.named_children if c != body)
            if body is not None:
                yield from self.commands(body, data, redirects + extra)
                if body.type != "command":
                    # tree-sitter-bash hangs `cd x && echo > f`'s redirect on the whole
                    # list; Bash applies it to the last command, so it resolves against
                    # the directory the list ends in, which self.cwd now holds.
                    self.redirect_writes("a redirect", extra, data)
            else:
                # A bare `> f` truncates f with no command at all.
                self.redirect_writes("a redirect", extra, data)
            for child in extra:
                yield from self.commands(child, data)
            return
        if kind == "command":
            words, assignments, inner = Words(), [], []
            for index, child in enumerate(node.children):
                field = node.field_name_for_child(index)
                if child.type == "variable_assignment":
                    assignments.append(self.assignment(child, data))
                elif field in {"name", "argument"}:
                    value = self.literal(child, data)
                    words.append(value)
                    words.tails.append(
                        static_tail(self.text(child, data)) if value is None else None
                    )
                elif child.type.endswith("redirect"):
                    inner.append(child)
            yield words, assignments, tuple(redirects) + tuple(inner)
            for child in node.children:
                yield from self.nested_substitutions(child, data)
            return
        # A subshell and each pipeline stage run in a child shell, so a cd inside does
        # not move the commands that follow. The consumer handles each yielded command
        # before the generator resumes, so restoring after the children is in order.
        if kind in {"declaration_command", "variable_assignment"}:
            names = {
                self.text(c.child_by_field_name("name"), data)
                for c in (
                    [node] if kind == "variable_assignment" else node.named_children
                )
                if c.type == "variable_assignment" and c.child_by_field_name("name")
            }
            if names & {"GIT_DIR", "GIT_WORK_TREE"}:
                self.git_elsewhere = True
        saved = (self.cwd, self.git_elsewhere)
        if kind == "pipeline":
            # Every stage runs in its own child shell, so a cd in one stage moves neither
            # the next stage nor what follows the pipeline.
            for child in node.children:
                self.cwd, self.git_elsewhere = saved
                yield from self.commands(child, data)
            self.cwd, self.git_elsewhere = saved
            return
        for child in node.children:
            yield from self.commands(child, data)
        if kind == "function_definition":
            # The body runs only if the function is called later in the call, which is
            # not tracked: a cd or export inside it makes the directory or repository
            # unknown from here on instead of moving or keeping it.
            cwd, elsewhere = self.cwd, self.git_elsewhere
            self.cwd = saved[0] if cwd == saved[0] else None
            self.git_elsewhere = saved[1] or elsewhere
        elif kind in {"subshell", "command_substitution", "process_substitution"}:
            self.cwd, self.git_elsewhere = saved

    def nested_substitutions(self, node, data):
        if node.type in {"command_substitution", "process_substitution"}:
            saved = self.cwd
            for child in node.children:
                yield from self.commands(child, data)
            self.cwd = saved
            return
        for child in node.children:
            yield from self.nested_substitutions(child, data)

    def assignment(self, node, data):
        name = node.child_by_field_name("name")
        value = node.child_by_field_name("value")
        return (
            self.text(name, data) if name is not None else None,
            self.literal(value, data) if value is not None else "",
        )

    def heredoc_body(self, redirects, data):
        for redirect in redirects:
            if redirect.type == "heredoc_redirect":
                for child in redirect.named_children:
                    if child.type == "heredoc_body":
                        return self.text(child, data)
                return ""
        return None

    def has_stdin(self, redirects, data):
        for redirect in redirects:
            if redirect.type in {"heredoc_redirect", "herestring_redirect"}:
                return True
            if redirect.type == "file_redirect":
                operator = next(
                    (c.type for c in redirect.children if not c.is_named), ""
                )
                if operator == "<":
                    return True
        return False

    # -- local classification ------------------------------------------------------

    def analyse(self, source):
        parsed = self.parse(source)
        if parsed is None:
            return
        root, data = parsed
        words_seen = self.static_words(root, data)
        self.imp_permit(root, data, words_seen)
        for words, assignments, redirects in self.commands(root, data):
            self.local(words, assignments, redirects, data, words_seen)

    def imp_permit(self, root, data, words_seen):
        """Any mention of imp-permit or its permits directory asks.

        A permit lets the imp-permit-gate pass one Contract-weakening edit; only the user
        issues it (conf.d/agent-hooks/imp_permit_gate.py). Running it through python3, a
        variable, xargs or a copy, or writing a permit file with python3 -c, all name it
        somewhere in the command, so the whole text is checked instead of the command
        name.

        A glob that may expand to it is position-aware: it asks everywhere except as an
        argument of a read or list tool (READ_TOOLS) whose output nothing runs or keeps,
        see glob_readonly_arguments."""
        # words_seen holds every static word, read-only arguments too: literal check only.
        texts, globs, stack = set(words_seen), set(), [root]
        readonly = self.glob_readonly_arguments(root, data)
        while stack:
            node = stack.pop()
            if node.type == "comment":
                continue
            if (node.start_byte, node.end_byte) in readonly:
                # A read-only argument is checked for a literal mention, not as a glob.
                texts |= self.leaf_texts(node, data)
                continue
            if node.child_count == 0 or node.type == "heredoc_body":
                globs.add(self.text(node, data))
            elif node.type in {"concatenation", "string"}:
                # "imp-"'permit' joins into one word only after quote removal.
                globs.add(self.literal(node, data) or "")
            stack.extend(node.children)
        texts |= globs
        if any(imp_permit_literal(t) for t in texts if t) or any(
            imp_permit_globbed(t) for t in globs if t
        ):
            self.decisions.ask(
                "the command names imp-permit or its permits directory; a permit lets "
                "one Contract-weakening edit through and only the user grants it"
            )

    def leaf_texts(self, node, data):
        found, stack = set(), [node]
        while stack:
            current = stack.pop()
            if current.child_count == 0 or current.type == "heredoc_body":
                found.add(self.text(current, data))
            elif current.type in {"concatenation", "string"}:
                found.add(self.literal(current, data) or "")
            stack.extend(current.children)
        return found

    def glob_readonly_arguments(self, root, data):
        """(start, end) byte spans of the argument nodes where an imp-permit glob passes.

        Only arguments of a simple command whose executable is in READ_TOOLS, that uses
        none of its run-a-program options (find -exec, fd -x, rg --pre) and whose output
        nothing runs or keeps: not inside $(…) or <(…), no write redirect other than
        /dev/null on it or on an enclosing compound, and every later pipeline stage a
        plain READ_TOOLS or FILTER_TOOLS command. Anything else (command word, operand
        of python3/bash/source/xargs, cp/mv/tee/redirect target, for-loop list, -c code,
        heredoc) keeps the strict glob check."""
        spans = set()

        def visit(node, tainted):
            kind = node.type
            if kind in {"command_substitution", "process_substitution"}:
                tainted = True
            if kind == "redirected_statement":
                body = node.child_by_field_name("body")
                extra = [c for c in node.named_children if c != body]
                kept = self.keeps_output(extra, data)
                for child in node.children:
                    visit(child, tainted or (child == body and kept))
                return
            if kind == "pipeline":
                stages = [c for c in node.children if c.is_named]
                for index, stage in enumerate(stages):
                    later = all(self.filter_stage(s, data) for s in stages[index + 1 :])
                    visit(stage, tainted or not later)
                return
            if kind == "command" and not tainted:
                arguments = self.readonly_command(node, data)
                for argument in arguments:
                    spans.add((argument.start_byte, argument.end_byte))
            for child in node.children:
                visit(child, tainted)

        visit(root, False)
        return spans

    def keeps_output(self, redirects, data):
        """A write redirect to anything but /dev/null (a copy that may be run later), or a
        duplication onto any fd but 1 and 2 (`exec 3>p; cat … >&3` copies into p)."""
        if any(t != "/dev/null" for t in self.redirect_targets(redirects, data)):
            return True
        stack = list(redirects)
        while stack:
            redirect = stack.pop()
            stack.extend(
                c for c in redirect.named_children if c.type.endswith("redirect")
            )
            if redirect.type != "file_redirect":
                continue
            operator = next((c.type for c in redirect.children if not c.is_named), "")
            destination = redirect.child_by_field_name("destination")
            if operator == ">&" and (
                destination is None
                or self.literal(destination, data) not in {"1", "2", "-"}
            ):
                return True
        return False

    def command_parts(self, node, data):
        """(base, args, argument nodes, inner redirects) of a command node, or Nones."""
        words, nodes, inner = [], [], []
        for index, child in enumerate(node.children):
            field = node.field_name_for_child(index)
            if field in {"name", "argument"}:
                words.append(self.literal(child, data))
                nodes.append(child)
            elif child.type.endswith("redirect"):
                inner.append(child)
        name, args = unwrap(words)
        if name is None:
            return None, [], [], inner
        if "/" in name or len(words) - len(args) > 1:
            # `./cat` or `/tmp/x/ls` may be a script the agent wrote, and a wrapper such
            # as `env PATH=. cat` may pick one: no base, so no tool set matches it.
            return None, args, nodes[len(words) - len(args) :], inner
        return posixpath.basename(name), args, nodes[len(words) - len(args) :], inner

    def readonly_command(self, node, data):
        """The argument nodes of a READ_TOOLS command that runs nothing, else []."""
        base, args, nodes, inner = self.command_parts(node, data)
        if base not in READ_TOOLS or self.keeps_output(inner, data):
            return []
        if any(c.type == "variable_assignment" for c in node.children):
            # PATH=. cat or RIPGREP_CONFIG_PATH=./c rg may run something else.
            return []
        if base in EXEC_OPTION_TOOLS and (
            # A word known only at run time could be -exec, -x or --pre.
            any(a is None for a in args) or runs_program(base, args)
        ):
            return []
        # `ls $(imp-p????t …)` runs the substitution: only substitution-free arguments
        # are read-only.
        return [n for n in nodes if not has_substitution(n)]

    def filter_stage(self, node, data):
        if node.type == "redirected_statement":
            node = node.child_by_field_name("body")
        if node is None or node.type != "command":
            return False
        base, args, _, _ = self.command_parts(node, data)
        if base in FILTER_TOOLS:
            return not filter_writes(base, args)
        return base in READ_TOOLS and not (
            base in EXEC_OPTION_TOOLS
            and (any(a is None for a in args) or runs_program(base, args))
        )

    def nested(self, code, words_seen):
        if code is None:
            return
        if self.nesting >= MAX_NESTING:
            self.decisions.ask("shell code nested too deeply to check")
            return
        self.nesting += 1
        try:
            parsed = self.parse(code)
            if parsed is None:
                return
            root, data = parsed
            seen = words_seen | self.static_words(root, data)
            for words, assignments, redirects in self.commands(root, data):
                self.local(words, assignments, redirects, data, seen)
        finally:
            self.nesting -= 1

    def local(self, words, assignments, redirects, data, words_seen):
        name, args = unwrap(words)
        if name is None:
            # `exec 3> f`, `exec >f` and a command named only at run time still open
            # their redirects.
            self.redirect_writes(
                (words[0] if words else None) or "a redirect", redirects, data
            )
            return
        base = posixpath.basename(name)
        self.prod_assignments(assignments, words, base, args)
        if base in {"cd", "pushd"}:
            self.change_directory(args, base)
            return
        if base == "popd":
            # The directory stack is not tracked.
            self.cwd = None
            return
        if base == "mkdir":
            for operand in positional(args, set("m"), {"--mode"}):
                created = self.resolve(operand)
                if created is not None:
                    self.created.add(created)
        if base in SHELLS:
            code = shell_code(args)
            if code is DYNAMIC:
                self.decisions.ask(f"{base} -c runs code built at run time")
                code = None
            elif code is None and self.has_stdin(redirects, data):
                code = self.heredoc_body(redirects, data)
            # A child shell's cd and exports end with it (eval below runs in this one).
            saved = (self.cwd, self.git_elsewhere)
            self.nested(code, words_seen)
            self.cwd, self.git_elsewhere = saved
        elif base == "eval" and args and all(a is not None for a in args):
            self.nested(" ".join(args), words_seen)
        if base == "git":
            # GIT_DIR/GIT_WORK_TREE point git at another repository than the directory.
            elsewhere = (
                self.git_elsewhere
                or any(n in {"GIT_DIR", "GIT_WORK_TREE"} for n, _ in assignments)
                or any(
                    w is not None and w.startswith(("GIT_DIR=", "GIT_WORK_TREE="))
                    for w in words
                )
            )
            replaced = any(n in GIT_CONFIG_ENV for n, _ in assignments) or any(
                w is not None and w.split("=", 1)[0] in GIT_CONFIG_ENV for w in words
            )
            self.git(args, elsewhere, replaced)
        elif base == "ssh":
            self.ssh(args, redirects, data, words_seen)
        elif base in {"scp", "rsync"}:
            self.copy_to_host(base, args)
        elif base == "mise":
            self.mise(args, words_seen)
        elif "--help" in args and base in CLOUD_VERB_FIRST | {
            "aws",
            "terraform",
            "tofu",
        }:
            pass
        elif base in {"terraform", "tofu"}:
            self.terraform(base, args)
        elif base == "aws":
            self.aws(args)
        elif base in CLOUD_VERB_FIRST:
            self.cloud(base, args)
        elif base == "curl":
            self.curl(args)
        if base not in {"mise"}:
            self.installers(base, args)
        self.credentials(base, args)
        self.prod_arguments(base, args, words)
        # unwrap returns a suffix of words, so the arguments' tails are the same suffix.
        tails = getattr(words, "tails", [])
        tails = tails[len(tails) - len(args) :] if len(tails) == len(words) else []
        self.switch_writes(base, args, redirects, data, tails)

    # -- human-controlled switches ---------------------------------------------------

    def absolute(self, path):
        path = expand_home(path)
        if path.startswith("/"):
            return posixpath.normpath(path)
        return self.resolve(path)

    def redirect_targets(self, redirects, data):
        targets = []
        # `cat <<'EOF' > f` nests the file redirect inside the heredoc redirect.
        stack = list(redirects)
        while stack:
            redirect = stack.pop(0)
            if redirect.type in {"heredoc_redirect", "herestring_redirect"}:
                stack.extend(
                    c for c in redirect.named_children if c.type.endswith("redirect")
                )
                continue
            if redirect.type != "file_redirect":
                continue
            operator = next((c.type for c in redirect.children if not c.is_named), "")
            destination = redirect.child_by_field_name("destination")
            if operator in WRITE_REDIRECTS and destination is not None:
                targets.append(self.literal(destination, data))
        return targets

    def redirect_writes(self, base, redirects, data):
        self.ask_switches(base, self.redirect_targets(redirects, data))

    def switch_writes(self, base, args, redirects, data, tails=()):
        targets = self.redirect_targets(redirects, data)
        operands = [a for a in args if a is not None and not a.startswith("-")]
        if base in WRITE_ANY or (
            base in IN_PLACE
            and any(
                a is not None
                and (
                    a.startswith(("--in-place", "--inplace"))
                    # -i.bak, -i'', -Ei, perl -pi.orig: any short cluster reaching i.
                    or re.match(r"-[A-Za-z]*i", a) is not None
                )
                for a in args
            )
        ):
            targets += operands
        elif base in WRITE_LAST:
            explicit, created = (
                self.into_directory(args, base, tails)
                if base in COPY_INTO_DIRECTORY
                else (False, [])
            )
            if base == "rsync":
                operands = positional(args, RSYNC_SHORT_VALUES, RSYNC_LONG_VALUES)
            # With -t DIR the last operand is a source, not the destination.
            targets += created if explicit else operands[-1:] + created
        elif base == "dd":
            targets += [a[3:] for a in operands if a.startswith("of=")]
        if base in COPY_INTO_DIRECTORY - WRITE_LAST:
            targets += self.into_directory(args, tails=tails)[1]
        self.ask_switches(base, targets)

    def into_directory(self, args, base="cp", tails=()):
        """(-t given, paths cp/mv/install/ln/rsync create when the destination is a directory).

        `cp src ~/.claude/` writes ~/.claude/<basename of src>; `cp -t dir src` too.
        rsync has no -t DIR (its -t keeps times) and skips its value options' values.
        A cp/rsync source ending in / or /. copies the directory's contents: the
        destination is then a directory even when it does not exist yet (rsync creates
        it), and the names it receives are unknown, so they count as settings.json."""
        directory, explicit, operands, index = None, False, [], 0
        tails = list(tails) if len(tails) == len(args) else [None] * len(args)
        # Static last component of each operand known only at run time (`$O/HEAD`).
        operand_tails = []
        if base == "rsync":
            operands, index = (
                positional(args, RSYNC_SHORT_VALUES, RSYNC_LONG_VALUES),
                len(args),
            )
            operand_tails = [None] * len(operands)
        while index < len(args):
            value = args[index]
            index += 1
            if value is None or not value.startswith("-") or value == "-":
                operands.append(value)
                operand_tails.append(tails[index - 1])
            elif value == "--":
                operands += args[index:]
                operand_tails += tails[index:]
                break
            elif value.startswith("--target-directory"):
                explicit = True
                if "=" in value:
                    directory = value.split("=", 1)[1]
                elif index < len(args):
                    directory = args[index]
                    index += 1
            elif not value.startswith("--"):
                cluster = re.match(r"-[A-Za-z]*?t(.*)", value)
                if cluster:
                    explicit = True
                    if cluster.group(1):
                        directory = cluster.group(1)
                    elif index < len(args):
                        directory = args[index]
                        index += 1

        def contents(source):
            return base in COPY_CONTENTS and (
                source.endswith(("/", "/.")) or source == "."
            )

        sources = operands
        if not explicit:
            if len(operands) < 2 or operands[-1] is None:
                return False, []
            directory, sources = operands[-1], operands[:-1]
            resolved = self.absolute(directory)
            if (
                not directory.endswith("/")
                and not (resolved is not None and os.path.isdir(resolved))
                and not any(s is not None and contents(s) for s in sources)
            ):
                return False, []
        if directory is None:
            return explicit, []
        directory = directory.rstrip("/") or "/"
        source_tails = operand_tails if explicit else operand_tails[:-1]
        found = []
        for source, tail in zip(sources, source_tails, strict=True):
            # A file whose name is only known at run time could be settings.json, and
            # so could anything inside a directory whose contents are copied. A run-time
            # prefix with a spelled-out last component (`$O/HEAD`) still names the file.
            if source is None:
                name = tail or "settings.json"
            elif contents(source):
                name = "settings.json"
            else:
                name = posixpath.basename(source.rstrip("/"))
            if name:
                found.append(posixpath.join(directory, name))
        return explicit, found

    def ask_switches(self, base, targets):
        for target in targets:
            if target is None:
                continue
            path = self.absolute(target)
            # Where a relative path lands is unknown after an untracked cd; a settings
            # file name is enough to ask then.
            if human_switch(path) or (
                path is None and posixpath.basename(target).casefold() in SETTINGS_NAMES
            ):
                self.decisions.ask(
                    f"{base} writes {target}, a Claude setting or hook switch the user "
                    "controls"
                )
                return

    def change_directory(self, args, base="cd"):
        target = next((a for a in args if a is None or not a.startswith("-")), None)
        if (
            args[-1:] == ["-"]
            or (target is None and args and args[-1] is None)
            or (base == "pushd" and (target is None or target.startswith("+")))
        ):
            # cd - ($OLDPWD) and pushd without a directory or with +N use the directory
            # stack, which is not tracked.
            self.cwd = None
        elif target is None:
            self.cwd = HOME
        elif self.cwd is not None:
            moved = posixpath.normpath(posixpath.join(self.cwd, expand_home(target)))
            # A cd into a directory that is missing and not created earlier in the call
            # fails (or is a glob or ~user), so where later commands run is unknown.
            exists = os.path.isdir(moved) or self.is_created(moved)
            self.cwd = moved if exists else None

    # -- H4: git ---------------------------------------------------------------------

    def git(self, args, elsewhere=False, replaced=False):
        repo, sub, rest = git_parts(args, self.cwd)
        if sub is None:
            return
        if elsewhere:
            repo = None
        self.record_created(repo, sub, rest)
        flags = {a for a in rest if a is not None}
        if replaced and sub in HOOKED:
            self.decisions.ask(
                f"git {sub} with GIT_CONFIG_* set may drop the configured git hooks"
            )
        self.git_hooks(args, sub, rest, flags)
        if (
            sub == "worktree"
            and rest[:1] == ["remove"]
            and ({"-f", "--force"} & flags or any(short_cluster(a, "f") for a in rest))
        ):
            self.decisions.deny(
                "git worktree remove --force discards the worktree's uncommitted and "
                "untracked files. Run `git worktree remove <path>` without --force; if git "
                "refuses because of local changes, stop and ask the user what to keep"
            )
            return
        if sub == "clean" and (
            "--force" in flags or any(short_cluster(a, "f") for a in rest)
        ):
            self.decisions.ask(
                "git clean -f deletes untracked files that no snapshot can keep"
            )
            return
        operation = git_discard(sub, rest, flags)
        if operation is not None:
            created = repo is not None and self.is_created(repo)
            self.decisions.discards.append((repo, operation, created))

    def git_hooks(self, args, sub, rest, flags):
        """Skipping or rerouting git hooks (main-pre-push among them) asks."""
        if sub in HOOKED and "--no-verify" in flags:
            self.decisions.ask(f"git {sub} --no-verify skips the git hooks")
            return
        if sub == "commit" and any(short_cluster(a, "n") for a in rest):
            self.decisions.ask("git commit -n skips the git hooks")
            return
        options = []
        for index, value in enumerate(args):
            if value == sub:
                break
            if value == "-c" and index + 1 < len(args):
                options.append(args[index + 1])
            elif value is not None and value.startswith("--config-env="):
                options.append(value.removeprefix("--config-env="))
            elif value == "--config-env" and index + 1 < len(args):
                options.append(args[index + 1])
        keys = [o.split("=", 1)[0].lower() for o in options if o is not None]
        if any(o is None for o in options) or any(
            k.startswith(HOOK_KEYS) for k in keys
        ):
            self.decisions.ask("git -c changes which git hooks run")
            return
        if sub == "config":
            operands = [a for a in rest if a is not None and not a.startswith("-")]
            reads = {"get", "get-all", "list", "--get", "--get-all", "--list", "-l"}
            if not (reads & flags or reads & set(operands[:1])) and any(
                o.lower().startswith(HOOK_KEYS) for o in operands
            ):
                self.decisions.ask("git config changes which git hooks run")

    def record_created(self, repo, sub, rest):
        """Remember the directory git clone/init/worktree add creates."""
        if repo is None:
            return
        target = None
        if sub == "clone":
            operands = positional(rest, set("bocj"), GIT_CLONE_VALUES)
            if len(operands) > 1:
                target = operands[1]
            elif operands and operands[0] is not None:
                name = operands[0].rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]
                target = name.removesuffix(".git")
        elif sub == "init":
            operands = positional(rest, set("b"), GIT_INIT_VALUES)
            target = operands[0] if operands else "."
        elif sub == "worktree" and rest[:1] == ["add"]:
            operands = positional(rest[1:], set("bB"), {"--reason"})
            target = operands[0] if operands else None
        if target:
            self.created.add(
                posixpath.normpath(posixpath.join(repo, expand_home(target)))
            )

    # -- H1: prod over ssh, scp/rsync, script arguments --------------------------------

    def ssh(self, args, redirects, data, words_seen):
        host, remote, dynamic, no_session = ssh_target(args)
        if no_session:
            return
        prod_hosts = self.targets.get("ssh_hosts", [])
        if host is None:
            if not dynamic:
                return
            named = sorted(
                w for w in words_seen if matches(w.rsplit("@", 1)[-1], prod_hosts)
            )
            if not named:
                return
            host = named[0]
        elif not matches(host, prod_hosts):
            return
        remote_check = Remote(self, host)
        if not remote:
            if self.has_stdin(redirects, data):
                body = self.heredoc_body(redirects, data)
                if body is None:
                    self.decisions.ask(
                        f"a script is piped into an ssh session on prod host {host}"
                    )
                else:
                    remote_check.script(body)
            else:
                self.decisions.ask(f"interactive ssh session on prod host {host}")
            return
        if any(w is None for w in remote):
            self.decisions.ask(
                f"ssh to prod host {host} with a command built at run time"
            )
            return
        command = " ".join(remote)
        if self.has_stdin(redirects, data) and reads_stdin_script(command):
            body = self.heredoc_body(redirects, data)
            if body is None:
                self.decisions.ask(
                    f"a script is piped into an ssh session on prod host {host}"
                )
                return
            remote_check.script(body)
            return
        remote_check.script(command)

    def copy_to_host(self, base, args):
        if base == "scp":
            operands = positional(args, SCP_VALUE_OPTIONS)
        else:
            operands = positional(args, RSYNC_SHORT_VALUES, RSYNC_LONG_VALUES)
        if len(operands) < 2:
            return
        destination = operands[-1]
        if destination is None or ":" not in destination:
            return
        host = destination.split(":", 1)[0].rsplit("@", 1)[-1]
        if matches(host, self.targets.get("ssh_hosts", [])):
            self.decisions.ask(f"{base} writes to prod host {host}")

    @staticmethod
    def rollout(base, args, extra=()):
        """True when the command names a rollout action in its executable (deploy.sh),
        an operand (kubectl -n api rollout, bash scripts/deploy.sh) or a runner task.

        Operands count by their last path component, so scripts/deploy.sh names deploy.
        install, up and push count only as task names: as plain words they are local
        work (NODE_ENV=production npm install, npm run build -- --out dist/up).
        """
        operands = [a for a in positional(args, set(), PROD_OPTIONS) if a is not None]
        tasks = task_names(base, operands)
        tokens = set()
        for word in [base, *(o for o in operands if o not in tasks), *extra]:
            tokens |= words_of(posixpath.basename(word.rstrip("/")))
        task_tokens = set().union(*(words_of(t) for t in tasks)) if tasks else set()
        return bool(
            tokens & (DEPLOY_ACTIONS - {"install", "up", "push"})
            or task_tokens & DEPLOY_ACTIONS
        )

    # A prod environment value alone is often a local build flavour (NODE_ENV=production
    # npm run build, webpack --env production); it asks only next to a rollout action.

    def prod_assignments(self, assignments, words, base, args):
        values = self.targets.get("values", [])
        for name, value in assignments:
            if (
                name
                and PROD_ASSIGNMENT.fullmatch(name)
                and matches(value, values)
                and self.rollout(base, args, [name])
            ):
                self.decisions.ask(f"{name}={value} targets prod: {summary(words)}")

    def prod_arguments(self, base, args, words):
        values = self.targets.get("values", [])
        for index, arg in enumerate(args):
            if arg is None:
                continue
            option, equals, value = arg.partition("=")
            if option == "--target" and base in BUILD_TARGET_COMMANDS:
                continue
            if option in PROD_OPTIONS and self.rollout(base, args):
                candidate = (
                    value
                    if equals
                    else (args[index + 1] if index + 1 < len(args) else None)
                )
                if matches(candidate, values):
                    self.decisions.ask(
                        f"{option} {candidate} targets prod: {summary(words)}"
                    )
                    return
        operands = [a for a in positional(args, set(), PROD_OPTIONS) if a is not None]
        tasks = task_names(base, operands)
        if tasks:
            # A prod token alone is often a local build flavour (build:prod); only tasks
            # that also name a rollout action (deploy:prod, just deploy prod) ask.
            tokens = set().union(*(words_of(t) for t in tasks))
            if tokens & set(values) and tokens & DEPLOY_ACTIONS:
                self.decisions.ask(
                    f"task {' '.join(tasks)} targets prod: {summary(words)}"
                )
                return
        if base in RUNNERS:
            # make deploy ENV=prod passes the assignment as an argument.
            for operand in operands:
                name, equals, value = operand.partition("=")
                if (
                    equals
                    and PROD_ASSIGNMENT.fullmatch(name)
                    and matches(value, values)
                    and self.rollout(base, args, [name])
                ):
                    self.decisions.ask(f"{operand} targets prod: {summary(words)}")
                    return

    # -- H8: cloud mutations -------------------------------------------------------------

    def cloud(self, base, args):
        if base == "bq" and bq_writes(args):
            self.decisions.ask("bq query may change data (not a plain SELECT/WITH)")
            return
        verb = first_verb(args)
        if verb is not None:
            self.decisions.ask(f"{base} {verb} changes cloud or account state")

    def aws(self, args):
        # Read operations are a small, regular set; everything else changes state.
        operands = positional(args, set(), AWS_GLOBAL_VALUES)
        if len(operands) < 2:
            return
        service, operation = operands[0], operands[1]
        if service is None or operation is None:
            self.decisions.ask("aws with a service or operation built at run time")
            return
        if service == "s3":
            write = operation not in {"ls", "presign"}
        else:
            write = not (
                operation in AWS_READ_OPERATIONS
                or operation.startswith(AWS_READ_PREFIXES)
            )
        if write:
            self.decisions.ask(f"aws {service} {operation} changes cloud state")

    def terraform(self, base, args):
        operands = [a for a in args if a is not None and not a.startswith("-")]
        if not operands:
            return
        if (
            operands[0] in TF_WRITE
            or (
                operands[0] == "state"
                and len(operands) > 1
                and operands[1] in TF_STATE_WRITE
            )
            or (
                operands[0] == "workspace"
                and len(operands) > 1
                and operands[1] in {"new", "delete"}
            )
        ):
            self.decisions.ask(
                f"{base} {' '.join(operands[:2])} changes infrastructure state"
            )

    def curl(self, args):
        if not any(a is not None and CLOUD_API.search(a) for a in args):
            return
        method = None
        for index, arg in enumerate(args):
            if arg is None:
                continue
            if arg in {"-X", "--request"} and index + 1 < len(args):
                method = (args[index + 1] or "").upper()
            elif arg.startswith("-X") and len(arg) > 2:
                method = arg[2:].upper()
            elif arg.startswith("--request="):
                method = arg.split("=", 1)[1].upper()
        data = any(
            a is not None
            and (
                a in CURL_DATA
                or a.startswith(tuple(f + "=" for f in CURL_DATA if f.startswith("--")))
            )
            for a in args
        )
        if method in CURL_WRITE_METHODS or (data and method not in {"GET", "HEAD"}):
            self.decisions.ask("curl writes to a cloud provider API")

    # -- H9: installers and package runners ------------------------------------------------

    def installers(self, base, args):
        operands = [a for a in args if a is None or not a.startswith("-")]
        sub = operands[0] if operands else None
        flags = {a for a in args if a is not None and a.startswith("-")}
        global_install = bool({"-g", "--global"} & flags)
        reason = None
        if base in {"npx", "bunx", "aubx", "pnpx", "uvx"}:
            reason = f"{base} downloads and runs a package"
        elif base == "npm" and sub in {"exec", "x"}:
            reason = f"npm {sub} downloads and runs a package"
        elif base == "npm" and sub in {
            "install",
            "i",
            "in",
            "ins",
            "inst",
            "insta",
            "instal",
            "isnt",
            "isnta",
            "isntal",
            "isntall",
            "add",
        }:
            if global_install or len(operands) > 1:
                reason = "npm install adds a new package"
        elif base == "pnpm" and sub == "dlx":
            reason = "pnpm dlx downloads and runs a package"
        elif base in {"pnpm", "yarn", "bun", "aube"} and sub == "add":
            reason = f"{base} add installs a new package"
        elif (
            base in {"pnpm", "bun", "aube"}
            and sub in {"install", "i"}
            and (global_install or len(operands) > 1)
        ):
            reason = f"{base} install adds a new package"
        elif base == "yarn" and sub in {"dlx", "global"}:
            reason = f"yarn {sub} installs or runs a new package"
        elif base in {"bun", "aube"} and sub == "x":
            reason = f"{base} x downloads and runs a package"
        elif base == "brew" and sub in {"install", "reinstall", "upgrade", "tap"}:
            reason = f"brew {sub} installs software"
        elif (
            # Options, with values, may come before install (pip --index-url U install,
            # python -m pip -q install), so look for install anywhere.
            base in {"pip", "pip3"}
            and "install" in args
            and pip_adds(args)
            or (
                re.fullmatch(r"python[0-9.]*", base)
                and args[:2] == ["-m", "pip"]
                and "install" in args[2:]
                and pip_adds(args[2:])
            )
        ):
            reason = "pip install adds packages"
        elif base == "uv" and (
            (
                sub == "pip"
                and "install" in operands[1:2]
                and pip_adds(args[args.index("pip") + 1 :])
            )
            or sub == "add"
            or (sub == "tool" and operands[1:2] and operands[1] in {"install", "run"})
        ):
            reason = f"uv {sub} installs or runs a new package"
        elif base == "pipx" and sub in {"install", "run", "inject"}:
            reason = f"pipx {sub} installs or runs a package"
        elif base == "cargo" and sub in {"install", "binstall"}:
            reason = f"cargo {sub} installs a crate"
        elif base == "go" and (
            sub == "install"
            or (sub == "run" and any(a and "@" in a for a in operands[1:]))
        ):
            reason = f"go {sub} downloads and builds a module"
        elif base == "gem" and sub == "install":
            reason = "gem install installs a gem"
        elif base == "nix" and sub in {"shell", "run"}:
            reason = f"nix {sub} fetches and runs a package"
        elif (
            base == "nix"
            and sub == "profile"
            and operands[1:2] in (["install"], ["add"])
        ):
            reason = "nix profile install adds a package"
        elif base == "nix-shell" and (
            {"-p", "--packages"} & flags or any(short_cluster(a, "p") for a in args)
        ):
            reason = "nix-shell -p fetches packages"
        elif base == "nix-env" and (
            {"-i", "--install"} & flags or any(short_cluster(a, "i") for a in args)
        ):
            reason = "nix-env -i installs a package"
        if reason is not None:
            self.decisions.ask(reason)

    def mise(self, args, words_seen):
        operands = [a for a in args if a is None or not a.startswith("-")]
        sub = operands[0] if operands else None
        if sub in {"exec", "x", "use", "u", "install", "i"}:
            split = args.index("--") if "--" in args else len(args)
            specs = [
                a for a in args[:split] if a is not None and not a.startswith("-")
            ][1:]
            backend = [s for s in specs if ":" in s]
            if backend:
                self.decisions.ask(
                    f"mise {sub} {backend[0]} fetches a package from a backend"
                )
            if sub in {"exec", "x"} and split < len(args):
                inner = args[split + 1 :]
                self.local(inner, [], (), b"", words_seen)

    # -- H7: credentials -------------------------------------------------------------------

    def credentials(self, base, args):
        roots = [expand_home(p) for p in CREDENTIAL_PATHS]
        allowed = [expand_home(p) for p in CREDENTIAL_EXCEPTIONS]

        def under(path, prefixes):
            return any(path == r or path.startswith(r + "/") for r in prefixes)

        for arg in args:
            if arg is None:
                continue
            path = arg.split("=", 1)[-1] if arg.startswith("-") else arg
            path = expand_home(path)
            if not path.startswith("/") and self.cwd is not None:
                path = posixpath.normpath(posixpath.join(self.cwd, path))
            if under(path, roots) and not under(path, allowed):
                self.decisions.ask(f"{base} touches credential path {arg}")
                return
        operands = [a for a in args if a is not None and not a.startswith("-")]
        token = (
            (base == "gh" and operands[:2] == ["auth", "token"])
            or (
                base == "gcloud"
                and "auth" in operands
                and any(o.startswith("print-") for o in operands)
            )
            or (
                base == "security"
                and operands[:1]
                and operands[0] in {"find-generic-password", "find-internet-password"}
            )
            or (
                base == "aws"
                and (
                    operands[:2] == ["configure", "get"]
                    or bool(AWS_SECRET_OPERATIONS & set(operands))
                    or (
                        "--with-decryption" in args
                        and any(o.startswith("get-parameter") for o in operands)
                    )
                )
            )
            or (base == "gcloud" and "secrets" in operands and "access" in operands)
            or (base == "az" and operands[:2] == ["account", "get-access-token"])
            or (base == "op" and operands[:1] and operands[0] in {"read", "item"})
            or (base == "bw" and operands[:1] == ["get"])
            or (
                base == "sops"
                and ({"-d", "--decrypt"} & set(args) or operands[:1] == ["decrypt"])
            )
            or (base == "age" and {"-d", "--decrypt"} & set(args))
            or (base == "doppler" and operands[:1] == ["secrets"])
        )
        if token:
            self.decisions.ask(f"{base} reads a credential or secret")


class Remote:
    """Read-only check of a command that runs on a prod host."""

    def __init__(self, shell, host):
        self.shell = shell
        self.host = host
        self.nesting = 0
        self.words_seen = set()

    def script(self, code):
        if self.nesting >= MAX_NESTING:
            self.shell.decisions.ask(f"nested remote code on prod host {self.host}")
            return
        parsed = self.shell.parse(code)
        if parsed is None:
            self.shell.decisions.ask(
                f"unparseable remote command on prod host {self.host}"
            )
            return
        root, data = parsed
        if self.writes_files(root, data):
            self.shell.decisions.ask(
                f"remote command writes files on prod host {self.host}"
            )
            return
        self.words_seen |= self.shell.static_words(root, data)
        self.nesting += 1
        try:
            for words, _assignments, redirects in self.shell.commands(root, data):
                if not self.read_only(words, redirects, data):
                    self.shell.decisions.ask(
                        f"write on prod host {self.host}: {summary(words)}"
                    )
                    return
        finally:
            self.nesting -= 1

    def writes_files(self, root, data):
        stack = [root]
        while stack:
            node = stack.pop()
            if node.type == "file_redirect":
                operator = next((c.type for c in node.children if not c.is_named), "")
                targets = [
                    self.shell.literal(c, data)
                    for c in node.named_children
                    if c.type != "file_descriptor"
                ]
                if operator in {">", ">>", "&>", "&>>", ">|", "<>", ">&"} and not all(
                    t is not None and (t.startswith("/dev/") or t.isdigit())
                    for t in targets
                ):
                    return True
            stack.extend(node.children)
        return False

    def read_only(self, words, redirects, data):
        name, args = unwrap(words)
        if name is None:
            return not words
        base = posixpath.basename(name)
        operands = [a for a in args if a is None or not a.startswith("-")]
        sub = operands[0] if operands else None
        flags = {a for a in args if a is not None}
        if base in REMOTE_READ:
            return True
        if None in args and base in {
            "sort",
            "uniq",
            "sysctl",
            "hostname",
            "date",
            "yq",
            "dmesg",
            "awk",
            "gawk",
            "mawk",
            "nawk",
            "tree",
            "xxd",
            "bq",
        }:
            # The rules below read every argument; a run-time word could be a write flag.
            return False
        if base == "tree":
            return not any(a == "-o" or a.startswith("-o") for a in args)
        if base == "xxd":
            # A second operand is the output file.
            return len(positional(args, set("cglsoC"))) <= 1
        if base == "bq" and bq_writes(args):
            return False
        if base == "sort":
            return not any(
                a == "--output" or a.startswith("--output=") or short_has(a, "o")
                for a in args
            )
        if base == "uniq":
            return len(positional(args, set("fsw"))) <= 1
        if base == "sysctl":
            return not any(
                a in {"--write", "--load", "--system"}
                or short_has(a, "wp")
                or ("=" in a and not a.startswith("-"))
                for a in args
            )
        if base == "hostname":
            return not positional(args, set()) and not (
                {"-F", "--file", "-b", "--boot"} & flags
            )
        if base == "date":
            values = positional(args, set("rdf"), {"--date", "--reference", "--file"})
            return not any(
                a == "--set" or a.startswith("--set=") or short_has(a, "s")
                for a in args
            ) and all(v.startswith("+") for v in values)
        if base == "yq":
            return not any(a == "--inplace" or short_has(a, "i") for a in args)
        if base == "dmesg":
            return not any(
                a
                in {
                    "--clear",
                    "--read-clear",
                    "--console-off",
                    "--console-on",
                    "--console-level",
                }
                or short_has(a, "CcDEn")
                for a in args
            )
        if base in {"awk", "gawk", "mawk", "nawk"}:
            return not (
                {"-f", "--file", "-i", "--include"} & flags
                or any(AWK_WRITE.search(a) for a in args)
            )
        if base == "ssh":
            # A hop from the prod host to another host runs there; only a hop to another
            # prod host is checked again.
            host, remote, dynamic, no_session = ssh_target(args)
            if no_session:
                return True
            prod_hosts = self.shell.targets.get("ssh_hosts", [])
            if dynamic:
                # A loop variable host resolves to the prod names written in the script.
                named = sorted(
                    w
                    for w in self.words_seen
                    if matches(w.rsplit("@", 1)[-1], prod_hosts)
                )
                if not named:
                    return True
                host = named[0]
            elif not matches(host, prod_hosts):
                return True
            if not remote or any(w is None for w in remote):
                return False
            Remote(self.shell, host).script(" ".join(remote))
            return True
        if base in SHELLS:
            code = shell_code(args)
            if isinstance(code, str):
                self.script(code)
                return True
            return False
        if base in {".", "source"}:
            return bool(args) and args[0] is not None and args[0].startswith("/etc/")
        # sed, curl, wget, openssl and kubectl have write forms hidden in option clusters
        # and scripts (sed -ri, sed 'w f', curl -fsSLo f, openssl -out, kubectl auth
        # reconcile); on a prod host they always ask instead of being parsed.
        if base == "find":
            return not (
                {
                    "-delete",
                    "-exec",
                    "-execdir",
                    "-ok",
                    "-okdir",
                    "-fprint",
                    "-fprintf",
                    "-fls",
                }
                & flags
            )
        if base in {"systemctl", "service"}:
            return sub in {
                "status",
                "show",
                "cat",
                "list-units",
                "list-unit-files",
                "list-timers",
                "list-sockets",
                "is-active",
                "is-enabled",
                "is-failed",
                "list-dependencies",
                "get-default",
                None,
            }
        if base == "journalctl":
            return not any(
                a and a.startswith(("--vacuum", "--rotate", "--flush", "--sync"))
                for a in args
            )
        if base in {"docker", "podman", "nerdctl"}:
            second = operands[1] if len(operands) > 1 else None
            return sub in {
                "ps",
                "logs",
                "inspect",
                "images",
                "stats",
                "top",
                "version",
                "info",
                "port",
                "history",
                "diff",
                "events",
            } or (
                sub
                in {
                    "network",
                    "volume",
                    "image",
                    "container",
                    "system",
                    "compose",
                    "context",
                }
                and second
                in {
                    "ls",
                    "list",
                    "inspect",
                    "logs",
                    "ps",
                    "top",
                    "port",
                    "df",
                    "info",
                    "config",
                    "images",
                    "version",
                    "history",
                    "stats",
                    None,
                }
            )
        if base == "git":
            _repo, git_sub, rest = git_parts(args, "/")
            rest_flags = {a for a in rest if a is not None}
            if git_sub in {
                "status",
                "log",
                "show",
                "diff",
                "rev-parse",
                "ls-files",
                "ls-tree",
                "describe",
                "shortlog",
                "blame",
                "cat-file",
                "reflog",
                "rev-list",
                "grep",
                "check-ignore",
                "for-each-ref",
                "merge-base",
                "name-rev",
                "show-ref",
                "count-objects",
                "ls-remote",
            }:
                return True
            positionals = [a for a in rest if a is None or not a.startswith("-")]
            if git_sub == "symbolic-ref":
                return len(positionals) <= 1 and "--delete" not in rest_flags
            if git_sub == "tag":
                return not positionals or bool(
                    {"-l", "--list", "--contains", "--points-at", "--merged"}
                    & rest_flags
                )
            if git_sub == "branch":
                return not (
                    {
                        "-d",
                        "-D",
                        "-m",
                        "-M",
                        "-c",
                        "-C",
                        "--delete",
                        "--move",
                        "--copy",
                        "-f",
                        "--force",
                        "--set-upstream-to",
                        "-u",
                    }
                    & rest_flags
                )
            if git_sub == "remote":
                return [a for a in rest if a is not None][:1] in (
                    [],
                    ["-v"],
                    ["show"],
                    ["get-url"],
                )
            if git_sub == "config":
                return bool(
                    {"--get", "--get-all", "-l", "--list", "--get-regexp"} & rest_flags
                )
            return False
        if base == "ip":
            return not (
                {
                    "add",
                    "del",
                    "delete",
                    "flush",
                    "change",
                    "replace",
                    "set",
                    "append",
                    "prepend",
                    "save",
                    "restore",
                    "exec",
                }
                & flags
            )
        if base in CLOUD_VERB_FIRST:
            return first_verb(args) is None
        if base in {"terraform", "tofu"}:
            return (
                sub
                in {
                    "plan",
                    "show",
                    "output",
                    "validate",
                    "version",
                    "providers",
                    "graph",
                    "fmt",
                }
                and "-write" not in flags
            )
        if base == "mise":
            return sub in {
                "which",
                "ls",
                "list",
                "current",
                "where",
                "doctor",
                "version",
                "env",
                "tasks",
                "config",
                "outdated",
                None,
            }
        if base == "patronictl":
            positional_words = [
                a for a in args if a is not None and not a.startswith("-")
            ]
            # -c takes the config path, which is the first positional word seen here.
            verbs = [w for w in positional_words if not w.startswith("/")]
            return verbs[:1] in (
                ["list"],
                ["history"],
                ["show-config"],
                ["topology"],
                ["version"],
                [],
            )
        if base in {"crontab"}:
            return flags == {"-l"}
        if base in {"dpkg", "rpm"}:
            return bool({"-l", "-s", "-L", "-q", "-qa", "--list", "--status"} & flags)
        if base in {"apt", "apt-cache"}:
            return sub in {"list", "show", "search", "policy", "depends", "rdepends"}
        if base in {
            "timedatectl",
            "hostnamectl",
            "localectl",
            "loginctl",
            "networkctl",
            "resolvectl",
        }:
            return sub in {"status", "show", "list", "list-sessions", None}
        if base in {"env", "printenv"}:
            return False
        return False


IMP_PERMIT = re.compile(r"imp[-_]permit(?![-_]gate)", re.IGNORECASE)
IMP_PERMIT_NAMES = ("imp-permit", "imp_permit", "imp-permits", "imp_permit.py")
# {a,b} and {a..z} groups that Bash brace expansion rewrites (not ${var} or find's {}).
BRACE = re.compile(r"(?<!\$)\{([^{}]*)\}")
BRACE_RANGE = re.compile(r"(\w)\.\.(\w)")
BRACKET = re.compile(r"\[!?\]?[^\]]*\]")
# A glob needs this many literal characters (not counting a .py suffix) before it counts
# as naming imp-permit, so `*`, `*.py`, `*s`, `i*` or `[a-z]*` (which also match every
# ordinary name) stay silent.
GLOB_LITERALS = 3


def expand_braces(word, limit=64):
    """The words Bash brace expansion makes of word; a {x..y} range becomes [x-y]."""
    done, todo = [], [word]
    while todo and len(done) + len(todo) <= limit:
        current = todo.pop()
        group = next(
            (
                m
                for m in BRACE.finditer(current)
                if "," in m.group(1) or BRACE_RANGE.fullmatch(m.group(1))
            ),
            None,
        )
        if group is None:
            done.append(current)
            continue
        span = BRACE_RANGE.fullmatch(group.group(1))
        choices = (
            ["[{}-{}]".format(*sorted(span.groups()))]
            if span
            else group.group(1).split(",")
        )
        todo += [current[: group.start()] + c + current[group.end() :] for c in choices]
    return done + todo


def imp_permit_glob(name):
    """A glob that may expand to imp-permit, imp_permit(.py) or imp-permits."""
    # The .py suffix is not part of the name: `*.py` is not about imp_permit.py.
    literals = re.sub(r"[*?]", "", BRACKET.sub("", name.removesuffix(".py")))
    return (
        any(c in name for c in "*?[")
        and len(literals) >= GLOB_LITERALS
        and any(fnmatch.fnmatchcase(n, name) for n in IMP_PERMIT_NAMES)
    )


def imp_permit_literal(text):
    """imp-permit, imp_permit.py or imp-permits/ (not imp-permit-gate), also after brace
    expansion (`imp{-,_}permit`)."""
    if IMP_PERMIT.search(text):
        return True
    return any(
        IMP_PERMIT.search(expanded)
        for word in text.split()
        for expanded in expand_braces(word.strip("'\"();|&`"))
    )


def imp_permit_globbed(text):
    """A word that, after brace expansion, is a glob that may expand to imp-permit
    (`imp-p????t`, `i*-p*t`, find -name 'imp-p*')."""
    return any(
        imp_permit_glob(posixpath.basename(expanded.rstrip("/")).lower())
        for word in text.split()
        for expanded in expand_braces(word.strip("'\"();|&`"))
    )


# Tools that only read or list what an imp-permit glob names: in their argument
# positions the glob passes (glob_readonly_arguments). bat (--pager), less/more (LESSOPEN)
# and every tool not listed keep the strict check.
READ_TOOLS = {
    "ls",
    "tree",
    "stat",
    "file",
    "du",
    "wc",
    "cat",
    "head",
    "tail",
    "grep",
    "egrep",
    "fgrep",
    "rg",
    "fd",
    "fdfind",
    "find",
}
# Later pipeline stages that only filter text, so a listing piped into them runs nothing.
FILTER_TOOLS = {"sort", "uniq", "cut", "tr", "column", "nl"}


def filter_writes(base, args):
    """sort -o FILE and uniq IN OUT write a file themselves, so they keep what they read."""
    if any(a is None for a in args):
        return True
    if base == "sort":
        return any(
            a.startswith("--output")
            or (a.startswith("-") and not a.startswith("--") and "o" in a[1:])
            for a in args
        )
    if base == "uniq":
        return len([a for a in args if a == "-" or not a.startswith("-")]) > 1
    return False


def has_substitution(node):
    """Whether $(…), `…` or <(…) appears anywhere under node."""
    stack = [node]
    while stack:
        current = stack.pop()
        if current.type in {"command_substitution", "process_substitution"}:
            return True
        stack.extend(current.children)
    return False


# READ_TOOLS with options that run a program (runs_program).
EXEC_OPTION_TOOLS = {"find", "fd", "fdfind", "rg"}


def runs_program(base, args):
    """find -exec/-execdir/-ok/-okdir, fd -x/-X/--exec(-batch), rg --pre."""
    if base == "find":
        return any(a in {"-exec", "-execdir", "-ok", "-okdir"} for a in args)
    if base in {"fd", "fdfind"}:
        return any(
            a.startswith("--exec")
            or (
                a.startswith("-")
                and not a.startswith("--")
                and a[1:].isalpha()
                and ("x" in a[1:] or "X" in a[1:])
            )
            for a in args
        )
    if base == "rg":
        return any(a == "--pre" or a.startswith("--pre=") for a in args)
    return False


def short_cluster(word, letter):
    return (
        word is not None
        and word.startswith("-")
        and not word.startswith("--")
        and len(word) > 1
        and letter in word[1:]
        and word[1:].isalpha()
    )


class Words(list):
    """A command's static words (None where only known at run time), with tails[i] the
    spelled-out last path component of a run-time word (`$O/HEAD` -> HEAD), else None."""

    def __init__(self):
        super().__init__()
        self.tails = []


# A run-time word ending in /NAME with NAME spelled out, optionally closing a "…" string.
STATIC_TAIL = re.compile(r"(?s).*[^/\s]/([A-Za-z0-9._@+-]+)\"?")


def static_tail(text):
    """NAME when text is `<anything>/NAME`; None when the last component is dynamic."""
    match = STATIC_TAIL.fullmatch(text)
    return match.group(1) if match and match.group(1) not in {".", ".."} else None


def unwrap(words):
    """The executable and its arguments after known prefixes such as env or sudo."""
    index = 0
    while index < len(words):
        value = words[index]
        if value is None:
            return None, []
        base = posixpath.basename(value)
        index += 1
        if base not in WRAPPERS:
            return value, words[index:]
        if base == "command" and words[index : index + 1] in (["-v"], ["-V"]):
            # command -v/-V only looks a name up; it runs nothing.
            return None, []
        skip_positional = POSITIONAL_PREFIX.get(base, 0)
        operands = WRAPPER_OPERANDS.get(base, set())
        while index < len(words):
            item = words[index]
            if item is None:
                return None, []
            if item == "--":
                index += 1
                break
            if item in operands or (
                # A short-option cluster such as sudo -iu USER ends in a value option.
                not item.startswith("--")
                and len(item) > 2
                and item.startswith("-")
                and f"-{item[-1]}" in operands
            ):
                index += 2
            elif item.startswith("-") or base == "env" and "=" in item:
                index += 1
            elif skip_positional:
                skip_positional -= 1
                index += 1
            else:
                break
    return None, []


def shell_code(args):
    """The -c script of a shell call: its text, DYNAMIC, or None without -c.

    Options are skipped with their values (-o pipefail, -euo pipefail, --rcfile f), so
    the script is the first operand once -c has been seen.
    """
    index, command = 0, False
    while index < len(args):
        arg = args[index]
        if arg is None:
            return DYNAMIC if command else None
        if arg in {"--", "-"}:
            index += 1
            break
        if arg.startswith("--"):
            index += 2 if arg in {"--rcfile", "--init-file"} else 1
            continue
        if arg[:1] in {"-", "+"} and len(arg) > 1:
            letters = arg[1:]
            command |= "c" in letters
            index += 2 if letters[-1] in {"o", "O"} else 1
            continue
        break
    if not command or index >= len(args):
        return None
    return DYNAMIC if args[index] is None else args[index]


def reads_stdin_script(command):
    try:
        parts = shlex.split(command)
    except ValueError:
        return False
    name, args = unwrap(parts)
    if name is None or posixpath.basename(name) not in SHELLS:
        return False
    return (
        not args
        or "-s" in args
        or all(a.startswith("-") and "c" not in a for a in args)
    )


def git_parts(args, cwd):
    """(repository directory or None, subcommand, remaining words) of git arguments."""
    index, repo = 0, cwd
    while index < len(args):
        value = args[index]
        if value is None:
            return None, None, []
        if not value.startswith("-"):
            break
        if value == "-C":
            target = args[index + 1] if index + 1 < len(args) else None
            if target is None or repo is None:
                repo = None
            else:
                repo = posixpath.normpath(posixpath.join(repo, expand_home(target)))
            index += 2
            continue
        if value.split("=", 1)[0] in {"--git-dir", "--work-tree"}:
            # The repository is named separately from the directory; not tracked.
            repo = None
        index += 2 if value in {"-c", "--git-dir", "--work-tree", "--namespace"} else 1
    if index >= len(args) or args[index] is None:
        return repo, None, []
    return repo, args[index], args[index + 1 :]


def git_discard(sub, rest, flags):
    # Any operand may be a path (git checkout src/foo.py discards its changes); with a
    # branch operand the snapshot is only an unused ref. Creating a branch keeps the
    # working tree.
    if sub in {"checkout", "restore"} and (
        {"--ours", "--theirs", "-m", "--merge"} & flags
        or any(a.startswith("--conflict") for a in flags)
    ):
        # Picking a side of a conflict is resolution, and git stash create cannot run
        # while paths are unmerged.
        return None
    if (
        sub == "checkout"
        and not {"-b", "-B", "--orphan"} & flags
        and (
            {"--", "-f", "--force", "."} & flags
            or any(a is None or not a.startswith("-") for a in rest)
        )
    ):
        return "checkout"
    if sub == "switch" and (
        {"-f", "--force", "--discard-changes"} & flags
        or any(short_cluster(a, "f") for a in rest)
    ):
        return "switch --discard-changes"
    if sub == "restore":
        staged_only = {"--staged", "-S"} & flags and not {"--worktree", "-W"} & flags
        return None if staged_only else "restore"
    if sub == "reset" and "--hard" in flags:
        return "reset --hard"
    if sub == "stash" and rest[:1] and rest[0] in {"drop", "clear"}:
        return f"stash {rest[0]}"
    return None


def ssh_target(args):
    """(host, remote words, host was dynamic, no session) of ssh arguments.

    No session means an option before the host queries configuration or a control
    master (-G, -V, -O, -Q) instead of connecting; options in the remote command,
    such as wget -O, do not count.
    """
    index, no_session = 0, False
    while index < len(args):
        value = args[index]
        if value is None:
            # A run-time word is taken as the host, so its remote command is still read.
            return None, args[index + 1 :], True, no_session
        if value == "--":
            index += 1
            break
        if value.startswith("-") and len(value) > 1:
            option = value[1:]
            takes = False
            # Letters after a value option are its value (-oLogLevel=VERBOSE), not flags.
            for position, letter in enumerate(option):
                if letter in SSH_VALUE_OPTIONS:
                    no_session |= letter in {"O", "Q"}
                    takes = position == len(option) - 1
                    break
                no_session |= letter in {"G", "V"}
            index += 2 if takes else 1
            continue
        break
    if index >= len(args):
        return None, [], False, no_session
    if args[index] is None:
        # ssh -- "$host" …: the host after -- is a run-time word as well.
        return None, args[index + 1 :], True, no_session
    return args[index].rsplit("@", 1)[-1], args[index + 1 :], False, no_session


def positional(args, value_options, long_values=frozenset()):
    """Operands, skipping options and the values of the listed value options."""
    found, index = [], 0
    while index < len(args):
        value = args[index]
        if value is not None and value.startswith("-") and len(value) > 1:
            if value.startswith("--"):
                index += 2 if value in long_values else 1
            else:
                index += 2 if value[-1] in value_options else 1
            continue
        found.append(value)
        index += 1
    return found


def words_of(text):
    """Lower-case name tokens of a word: deploy:prod, db_migrate, build-prod.sh."""
    return set(re.split(r"[\s:_.=/-]", text.lower())) - {""}


def task_names(base, operands):
    """Task operands of runner commands (make deploy release, npm --prefix web run x)."""
    if base in RUNNERS:
        return [o for o in operands if "/" not in o and "=" not in o]
    if base in SCRIPT_RUNNERS | {"mise"}:
        for index, operand in enumerate(operands):
            if operand in {"run", "r"}:
                return operands[index + 1 : index + 2]
    return []


def short_has(word, letters):
    """A short-option word (-uo, -ofile) whose letters include one of letters."""
    return (
        word is not None
        and word.startswith("-")
        and not word.startswith("--")
        and len(word) > 1
        and any(letter in word[1:] for letter in letters)
    )


def first_verb(args):
    """The first mutating verb before any read verb in verb-first cloud CLIs."""
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg is None:
            return None
        if arg.startswith("-"):
            skip = arg in CLOUD_VALUE_OPTIONS
            continue
        if arg in READ_VERBS or arg.startswith(
            ("get-", "list-", "describe-", "print-")
        ):
            return None
        if MUTATE_VERB.fullmatch(arg):
            return arg
    return None


def pip_adds(args):
    """True unless every input comes from -r/-c requirement or constraint files."""
    index = 0
    # Options may come before install (pip -q install -r requirements.txt).
    rest = args[args.index("install") + 1 :] if "install" in args else args
    while index < len(rest):
        value = rest[index]
        if value is None:
            return True
        if value in {"-r", "--requirement", "-c", "--constraint"}:
            index += 2
            continue
        if value in {"-e", "--editable"}:
            return True
        if value.startswith("-"):
            index += 1
            continue
        return True
    return False


# -- MCP ----------------------------------------------------------------------------------


def mcp(tool, targets, decisions):
    parts = tool.split("__")
    if len(parts) < 3 or parts[0] != "mcp":
        return
    server, name = parts[1], "__".join(parts[2:])
    if not matches(server, targets.get("mcp_servers", [])):
        return
    words = re.findall(
        r"[a-z0-9]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()
    )
    if not words or words[0] not in READ_PREFIXES or MCP_WRITE_TOKENS & set(words):
        decisions.ask(f"MCP tool {name} on prod server {server} may change prod")


def bq_writes(args):
    """True for a bq query that is not a plain SELECT/WITH or that writes a table."""
    operands = [a for a in args if a is None or not a.startswith("-")]
    # Global option values (--project_id p) come before the command, so look for query
    # anywhere rather than first.
    if "query" not in operands:
        return False
    after = operands[operands.index("query") + 1 :]
    if any(
        a is not None
        and a.split("=", 1)[0]
        in {
            "--destination_table",
            "--replace",
            "--append_table",
            "--destination_schema",
        }
        for a in args
    ):
        return True
    sql = after[-1] if after else None
    return (
        sql is None
        or not re.match(r"\s*\(?\s*(select|with)\b", sql, re.IGNORECASE)
        # A script with more statements after the first may change data.
        or re.search(r";\s*\S", sql) is not None
    )


# -- git snapshots ------------------------------------------------------------------------


def snapshot(repo, operation, stamp, decisions, created=False):
    def git(*args, env=None):
        return subprocess.run(
            [GIT, "-c", "core.hooksPath=/dev/null", "-C", repo, *args],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            env={**os.environ, **(env or {})},
        )

    if not os.path.isdir(repo):
        if created:
            # An earlier command in the same call creates it (git clone, mkdir), so it
            # holds no uncommitted work yet.
            return
        decisions.ask(
            f"{repo} does not exist, so where git {operation} runs is unknown and "
            "nothing was snapshotted"
        )
        return
    if git("rev-parse", "--is-inside-work-tree").returncode != 0:
        # Either the tracked directory is wrong or git will fail anyway; asking is
        # cheap, a discard without a snapshot is not.
        decisions.ask(
            f"{repo} is not a git work tree, so nothing was snapshotted before "
            f"git {operation}"
        )
        return
    if git("rev-parse", "--verify", "-q", "HEAD").returncode != 0:
        # An unborn branch has no commit for git stash create to build on.
        return
    if operation.startswith("stash"):
        listed = git("stash", "list", "--format=%H")
        if listed.returncode != 0:
            decisions.ask(f"could not list stashes before git {operation}")
            return
        commits = listed.stdout.split()
    else:
        # git stash create refreshes the index under .git/index.lock; a timeout would
        # kill it and leave that lock behind, blocking every later git write in the
        # repository. A private copy of the index keeps the real one untouched. copy2
        # keeps the index's mtime: git rechecks a racily clean entry (one not older than
        # the index file) by content, and a fresh mtime on the copy would make it trust
        # the stale stat and miss a same-size edit made in the second of the last commit.
        index = git("rev-parse", "--git-path", "index").stdout.strip()
        index = index if os.path.isabs(index) else os.path.join(repo, index)
        with tempfile.TemporaryDirectory(prefix="agent-guard-") as scratch:
            private = os.path.join(scratch, "index")
            if os.path.isfile(index):
                shutil.copy2(index, private)
            created = git("stash", "create", env={"GIT_INDEX_FILE": private})
        if created.returncode != 0:
            unmerged = git("ls-files", "-u").stdout.strip()
            state = " while a merge or rebase has unmerged paths" if unmerged else ""
            decisions.ask(
                f"could not snapshot local changes before git {operation}{state}"
            )
            return
        commits = created.stdout.split()[:1]
    for index, commit in enumerate(commits):
        ref = f"refs/agent-safety/{stamp}" + (f"-{index}" if len(commits) > 1 else "")
        updated = git(
            "update-ref", "-m", f"agent-guard before git {operation}", ref, commit
        )
        if updated.returncode != 0:
            decisions.ask(f"could not record a snapshot before git {operation}")
            return
        log(f"{repo} {ref} {commit} before git {operation}")


def log(line):
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(
            os.path.join(STATE, "snapshots.log"), "a", encoding="utf-8"
        ) as handle:
            handle.write(f"{datetime.now().isoformat(timespec='seconds')} {line}\n")
    except OSError:
        pass


# -- entry --------------------------------------------------------------------------------


def field(payload, snake, camel, default=None):
    return payload.get(snake, payload.get(camel, default))


def load_targets():
    try:
        with open(TARGETS, "rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return None
    return {
        k: [str(v) for v in data.get(k, [])]
        for k in ("ssh_hosts", "mcp_servers", "values")
    }


def emit(decision, reasons):
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": decision,
                    "permissionDecisionReason": "agent-guard: " + "; ".join(reasons),
                }
            }
        )
    )


def timeout(_signum, _frame):
    raise TimeoutError


def analyse(payload, decisions):
    if not isinstance(payload, dict):
        decisions.ask("hook input is not an object")
        return
    tool = field(payload, "tool_name", "toolName", "")
    tool_input = field(payload, "tool_input", "toolInput", {})
    if tool in EDIT_TOOLS:
        path = None
        if isinstance(tool_input, dict):
            path = tool_input.get("file_path") or tool_input.get("notebook_path")
        cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
        if not isinstance(path, str):
            decisions.ask(f"{tool} has no file path to check")
        elif human_switch(tool_path(path, cwd)):
            decisions.ask(
                f"{tool} writes {path}, a Claude setting or hook switch the user controls"
            )
        return
    targets = load_targets()
    if targets is None:
        decisions.ask(f"prod target list {TARGETS} is missing or invalid")
        return
    if isinstance(tool, str) and tool.startswith("mcp__"):
        mcp(tool, targets, decisions)
        return
    if tool not in {"Bash", "run_terminal_command"}:
        return
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or len(command) > MAX_BYTES:
        decisions.ask("shell command is missing or too large to check")
        return
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else os.getcwd()
    sys.path.append(PARSER_SITE)
    import tree_sitter_bash
    from tree_sitter import Language, Parser

    shell = Shell(
        Parser(Language(tree_sitter_bash.language())), decisions, targets, cwd
    )
    shell.analyse(command)
    if decisions.denies:
        return
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S") + f"-{os.getpid()}"
    for number, (repo, operation, created) in enumerate(decisions.discards):
        if repo is None:
            decisions.ask(
                f"cannot tell which repository git {operation} runs in to snapshot it"
            )
        else:
            # One ref name per discard, so a later snapshot in the same call does not
            # overwrite an earlier one (a dropped stash would be lost).
            snapshot(repo, operation, f"{stamp}-{number}", decisions, created)


def main():
    decisions = Decisions()
    signal.signal(signal.SIGALRM, timeout)
    signal.setitimer(
        signal.ITIMER_REAL, max(0.001, STARTED + TOTAL_SECONDS - time.monotonic())
    )
    try:
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        payload = json.loads(raw) if len(raw) <= MAX_BYTES else None
        analyse(payload, decisions)
    except TimeoutError:
        decisions.ask("agent-guard ran out of time checking this call")
    # Any unexpected failure asks rather than crashing, which onFailure would turn into
    # a block of every Bash call.
    except Exception as error:  # noqa: BLE001
        decisions.ask(f"agent-guard could not check this call ({type(error).__name__})")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    if decisions.denies:
        emit("deny", decisions.denies)
    elif decisions.asks:
        emit("ask", decisions.asks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
