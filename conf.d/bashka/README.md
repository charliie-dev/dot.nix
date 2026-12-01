# Bashka hooks for Claude Code and Grok Build

This integration denies supported, visible network-to-shell installer calls. It
never downloads, executes an installer, returns an `allow`, or rewrites tool input
from the hook. A denied call must be explicitly retried through
`~/.config/bashka/agent-run`, under the agent's existing permissions and sandbox.

The runner uses Bashka's normal `--non-interactive` mode with a fixed store policy:
GREEN and NEUTRAL can proceed; RED, StrongGate, Critical, and errors stop. It does
not use `--check` to authorize execution. Bashka 0.12.0 uses exit 1 for both
NEUTRAL checks and errors. The tests use check codes only to verify the categories
of harmless fixtures, never to choose an execution path.

## Supported boundary

- `curl`/`wget` pipelines into Bash, sh, dash, zsh, ksh, source, `.`, eval, or raw
  Bashka, including intermediate stages, newlines, absolute executables, and known
  `env`, `command`, and `sudo` prefixes.
- Download substitutions used as shell arguments, command strings, process
  substitutions, here-strings, or here-document stdin.
- Static shell `-c` strings, static eval strings, and shell here-document code.
- Raw Bashka consumers are denied too: callers must use the fixed runner rather
  than choose their own Bashka options or config.

Nonmatches produce no output. Malformed JSON, conflicting aliases, truncated
input, syntax errors, and controlled resource failures produce a valid deny.
A syntax-error deny also names the valid Bash that tree-sitter-bash 0.25.1 rejects
and its rewrite: a redirect after a heredoc on a pipeline line
(tree-sitter/tree-sitter-bash#350), a bare `==` word, and parentheses inside
`${var:+...}`.
ANSI-C quoting in executable names and static shell/eval code is rejected rather
than decoded; ordinary ANSI-C-quoted arguments to commands such as printf pass.
Claude snake_case and Grok camelCase fields are supported together, including
`PreToolUse`/`pre_tool_use` and `Bash`/`run_terminal_command` equivalents.

This is not a shell interpreter or a general sandbox. Classification is
conservative for visible connections and does not prove whether every connected
stage actually consumes its input. Files downloaded and executed later (even in
one tool call), aliases, dynamic executable variables, dynamic eval strings,
unknown wrapper options such as `env -S`, other programming languages, and other
execution tools are outside the boundary. Nonexecuting quoted text, comments,
ordinary package commands, and standalone downloads pass unchanged.

Bashka checks and executes the same top-level source through its native Bash
runner. This does not guarantee the provenance of later downloads. Scripts
requiring sh/zsh/source-specific semantics must not be silently changed to Bash.
There is no credential isolation, and ordinary installer environment remains
available. The installed Bashka binary and Nix store dependencies are trusted;
this does not defend against a malicious process running as the same user.

## Sandbox compatibility

The hook also denies forms that fail with `Operation not permitted` under the
Claude Code sandbox, with a separate "Sandbox guard" reason. It applies with or
without `dangerouslyDisableSandbox`, so disabling the sandbox is no way around it:
Apple `/usr/bin/diff` named with `<(...)` operands, any output `>(...)`, and static writes under `/tmp` or `/private/tmp` outside the sandbox's
own `/tmp/claude*` tree (write redirects, `mktemp`/`mkdir`/`touch`/`tee` operands,
and the destination of `cp`/`mv`/`install`/`ln`). Input `<(...)` to other tools,
including plain `diff`, passes: home-manager puts GNU diffutils ahead of
`/usr/bin` on PATH, and GNU diff reads `/dev/fd/N` in the sandbox where Apple diff
fails with `Operation not permitted`. An installer deny takes precedence. Dynamic paths such as `$TMPDIR/...`
and temp paths chosen inside other languages are out of scope.

Git operations listed in `sandbox.excludedCommands` (`push`, `fetch`, `pull`,
`ls-remote`, `clone`, `worktree add`, `remote set-url`, `branch
--set-upstream-to`, tag creation) must be the whole command: one plain `git ...`
call, optionally with leading env assignments and file redirects. Measured on
Claude Code 2.1.288, excludedCommands only honors trailing-`*` prefix patterns and
keeps pipes, lists, heredocs and wrapped calls sandboxed, so a compound or wrapped
form is denied with a request to split it. `git -C <path> ...` never matches;
when it is standalone it passes unchanged.

Commit and tag signing must stay on: `--no-gpg-sign`, `--no-sign`, a false
`-c commit.gpgsign=`/`-c tag.gpgsign=` and `git config` writes or unsets of those
keys are denied. These policy denials share one "Policy guard" reason.

`~/.config/bashka/post-tool-use-failure` is a separate hook for failed shell calls.
When the failure text shows an unreachable signing agent or missing signing key, it
adds context telling the agent to stop and ask the user to restart the
ssh-signing-agent service instead of bypassing signing; other failures, successes
and malformed input produce no output. Claude reports the failure as
`PostToolUseFailure` with an `error` string; on Darwin, `register-hooks` registers it
as a `PostToolUseFailure`/`Bash` group (other hosts do not register it in Claude
settings). Grok reads those settings too,
but reports a non-zero `run_terminal_command` exit as `PostToolUse` with
`toolResult.exit_code`, so home-manager also installs `~/.config/grok/hooks/bashka.json`
registering the same script for Grok's `PostToolUse` only.

## Startup and limits

All three executables start directly with Nix Python `-IS`, without a Bash
bootstrap. The parser site is explicit; the working directory, Python environment
search paths, user site, and site customization do not control imports. The runner
clears inherited Bash startup controls, exported Bash functions, `BASHFLAGS_*`,
and loader injection variables; it pins the native Bash search to Nix Bash first.
Installer arguments follow two literal `--` arguments, yielding native
`bash -s -- <installer arguments>`.

Budgets are shared across nested parses: 1 MiB JSON, 1 MiB cumulative UTF-8 source,
50,000 AST nodes, depth 32, eight nested parses, two seconds of parser/AST work,
and three seconds total including stdin. Registration sets a ten-second host
timeout and `"onFailure": "block"` (Claude Code 2.1.295 or later), so in Claude a
handler that cannot start, crashes with an exit code other than 0 or 2, prints
unparseable JSON, or reaches the host timeout blocks the Bash call instead of
letting it through. Grok ignores `onFailure` and stays fail-open; it has no
equivalent handler field. `install` upgrades an existing registration that lacks
`onFailure` in place; `remove` accepts either form. Tree-sitter 0.25.2 needs a callable source and a two-argument
`progress_callback(offset, has_error)`; parsing bytes ignores progress callbacks.
Original UTF-8 slices, not `node.text`, supply node content.

In Grok, and in Claude before 2.1.295, host startup failures, crashes and external
timeouts still fail open. On every platform, extreme scheduling pauses or other
hooks rewriting input afterward can bypass this guard; this integration does not
claim platform-level fail-closed behavior beyond Claude's `onFailure`.

## User-run deployment

Do not run activation or registration from an agent. Stop cc/gb and all settings
editors first. On the current Darwin host, build/activate from the path flake so
new local source files are included:

```sh
home-manager switch --flake 'path:/Users/charles/.config/home-manager#charles@24041-LABNB01'
```

On Darwin hosts, activation (`home.activation.registerClaudeHooks`, after
`linkGeneration`) runs `register-hooks install --settings-idle --quiet` on every
switch, with `$TMPDIR` set to the Claude config directory. While the Bashka binary is
missing it adds `--without-guard`, which leaves `PreToolUse` as it is, and warns. A
failed registration only warns; the switch still succeeds. Other hosts have no
activation and do not get `precompact-handoff.sh`; their `register-hooks` manages
only `PreToolUse`. On Darwin it owns four Claude hook groups:

| Event | Matcher | Command |
|---|---|---|
| `PreToolUse` | `Bash` | `~/.config/bashka/pre-tool-use` (timeout 10, `onFailure: block`) |
| `PostToolUseFailure` | `Bash` | `~/.config/bashka/post-tool-use-failure` (timeout 5) |
| `PreCompact` | `*` | `bash ~/.config/claude/hooks/precompact-handoff.sh` (timeout 5) |
| `Stop` | — | `hk agent stop-hook`, only under a directory with `hk.pkl` or `.config/hk.pkl` (timeout 600) |

`precompact-handoff.sh` comes from `conf.d/claude-hooks/` with `force = true`: a
hand-installed copy that differs is replaced instead of failing the collision check;
an identical copy stays a regular file until the source changes. `install` upgrades
in place the hand-registered forms (`bash '<path>'` for PreCompact; for Stop, the
bare `hk agent hooks --target claude-code` output and the earlier
`sh -c 'd=$PWD; …'` wrapper).

A switch while cc/gb runs gives up `--settings-idle`: a concurrent settings write
it detects makes activation print a warning and leave settings unchanged (the
switch still succeeds); an undetected one in the last-check/replace window can
still lose one of the two writes. After such a warning, stop cc/gb and run:

```sh
"$HOME/.config/bashka/register-hooks" install --settings-idle
```

The installed binary must already exist at
`~/.local/share/mise/installs/github-dmtr-kovalenko-bashka/latest/bashka`.
Missing binaries fail without invoking mise, a credential helper, or a fallback
shell. The agent does not install or refresh that binary.

The helper targets the configured XDG Claude `settings.json`, not an environment
selected alternative. It preserves unrelated JSON values and hook order, retains
file mode/group, rejects unexpected links/owners, leaves conflicting hooks unchanged,
and atomically replaces
from a restricted temporary file under `$TMPDIR`. `$TMPDIR` must be absolute and
on the same filesystem. It checks for concurrent changes before replacement, but
the last-check/replace window requires exclusive writers; `--settings-idle` is an
explicit acknowledgment, not a filesystem compare-and-swap guarantee. Existing
ACLs and extended attributes are not copied; review them before deployment if used.

At most one group per owned event is added, and only when no owned hook is
registered yet; a command that names an owned hook in any other form or place is a
conflict to reconcile by hand. A conflicting hook is left as it is and reported
while the other owned hooks are still written; events skipped by `--without-guard`
are neither added nor checked. Grok's enabled Claude compatibility supplies the
same `PreToolUse` hook; do not register a second Grok hook. Existing groups and
their indices are not reordered. Restart cc/gb
and verify one loaded hook in each, a bare installer denial, and the expected
fixed-entry allow/deny behavior. Check project/plugin hooks for later rewrites.
Live loading is a separate user-run acceptance check.

Remove only these hooks before removing their managed executables (and drop the
activation first, or the next switch registers them again):

```sh
"$HOME/.config/bashka/register-hooks" remove --settings-idle
```

## Isolated regression suite

`/opt/homebrew/bin/bats tests/apps/bashka-hooks.bats` builds synthetic-root entries
under a task-owned `mktemp` directory. No live settings are used. Native fixtures
require the verified Bashka 0.12.0 binary with SHA256
`b4a23d4361212ae582a5b1502b4d7a5d785658a9bf3142b02a8481f638fb2c9f`.
Downloads in severity fixtures are in constant-false branches and never run.
The suite fails rather than skipping a missing native binary. Other platforms
need a separately verified native fixture path and hash before running this suite.
