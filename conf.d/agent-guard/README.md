# agent-guard

Claude Code runs with `permissions.defaultMode: "bypassPermissions"`. These hooks put
back a confirmation for the calls that change production, cloud state or installed
software, and make discarded work recoverable instead of asking about every deletion.

| Area | Behaviour |
|---|---|
| Prod over ssh (`ssh_hosts`) | read-only remote commands pass; anything else, an interactive session or a piped script asks. `sed`, `curl`, `wget`, `openssl` and `kubectl` always ask on a prod host, since their write forms hide in option clusters and scripts (`sed -ri`, `curl -fsSLo`). Hops from a prod host to non-prod hosts pass |
| Prod copies and arguments | `scp`/`rsync` to a prod host asks. `--env/--stage/--target/--profile/--context prod` and `*ENV=prod` ask only when the command also names a rollout action (`deploy.sh`, `db:migrate`, `apply`, …), and so do runner tasks such as `deploy:prod`; a prod value alone (`NODE_ENV=production npm run build`) is a local build flavour. `--target` of `docker`/`podman`/`cargo` builds is a stage, not an environment |
| Prod MCP servers (`mcp_servers`) | tools whose names do not start with a read verb, or that also contain a write word (`find_and_replace`, `getOrCreateUser`), ask |
| Cloud and infrastructure | mutating verbs of `gcloud`, `gsutil`, `az`, `cf`, `gws` and `terraform`/`tofu` ask; for `aws` every operation asks except reads (`describe-`, `get-`, `list-`, `s3 ls`, …); `bq query` asks unless it is a plain `SELECT`/`WITH` without a destination table; write requests from `curl` to cloud APIs ask |
| Installers and package runners | `npx`, `bunx`, `aubx`, `uvx`, `npm exec/x`, `pnpm/yarn dlx`, `aube/bun x`, new or global package installs, `brew install`, `cargo/go install`, `mise exec/use/install <backend>:…`, `nix shell/run`, `nix-shell -p` ask; lockfile restores (`npm ci`, `npm install`, `--frozen-lockfile`, `uv sync`, `mise install`) pass |
| Credentials | Bash words naming credential paths (gcloud, kube, sops-nix, age, aws, docker, netrc, gh, npmrc, pypirc, ssh keys) and token or secret reads (`gh auth token`, `gcloud auth print-*`, `gcloud secrets versions access`, `aws secretsmanager get-secret-value`, `aws ssm get-parameter --with-decryption`, `sops -d`, …) ask. The ssh files the sandbox allows reading pass |
| git discards | `checkout` with a path or `--`/`.`/`-f` (not `-b`/`-B`/`--orphan`), `switch -f`/`--discard-changes`, `restore` (not `--staged` alone), `reset --hard`, `stash drop/clear` first save `git stash create` (or the stashes) as `refs/agent-safety/<time>`, then pass. Logged to `~/.local/state/agent-guard/snapshots.log`. An untracked repository (`git -C "$dir"`, `--git-dir`/`--work-tree`, `GIT_DIR`/`GIT_WORK_TREE` assigned or exported, after `cd -`, `popd`, or a `cd` into a missing directory) or a directory outside a work tree asks; a directory that `mkdir`, `git clone`, `git init` or `git worktree add` creates earlier in the same call, or an unborn branch, has nothing to snapshot and passes. `cd` inside a subshell, pipeline stage, command substitution or `bash -c` does not move later commands; a `cd` or `GIT_DIR` export inside a function body makes the directory or repository unknown after the definition, since whether the function is called is not tracked. Picking a conflict side (`--ours`, `--theirs`, `--merge`) is not a discard; any other discard while paths are unmerged asks. `git clean -f` asks |
| Human-controlled switches | writes to `settings.json`/`settings.local.json` in the Claude config dir (`$CLAUDE_CONFIG_DIR`, else `~/.claude`) or any `.claude` dir, to `<config>/hooks/` and the global state file `.claude.json` (`$CLAUDE_CONFIG_DIR/.claude.json` when set, else `$HOME/.claude.json`, where Claude Code keeps it, and `~/.claude/.claude.json`), and anywhere under `~/.local/state/agent-hooks` or `~/.local/state/read-image-shrink` ask. Write/Edit/MultiEdit/NotebookEdit paths are first resolved the way the tools do (leading `~`/`~/` with HOME, relative to the cwd, `..` folded lexically); every path component compares case-insensitively, since APFS writes `~/.config/CLAUDE/Settings.json` to the real file. Bash writes count redirects (also `exec 3> f`, `exec >f` and a command named at run time), `sed -i`/`perl -i`/`yq -i`, `rm`/`touch`/`chmod`/`tee`/`mv`/… operands, `dd of=`, and `cp`/`mv`/`install`/`ln`/`rsync` destinations including the names they create inside a destination directory (`cp -t`, a trailing `/`, an existing directory); a `cp`/`rsync` source ending in `/` or `/.` copies unknown names and counts as `settings.json`. A recursive copy of a directory that itself lands on a switch (`cp -r tpl/.claude repo/`) is not recognised; `exec 3<> f` does not parse and is left to Bashka's parse-failure deny |
| imp-permit | any Bash word naming `imp-permit`, `imp_permit`(`.py`) or `imp-permits` asks, case-insensitively, after quote removal and brace expansion (`imp{-,_}permit`), including heredoc bodies and assigned values but not comments; the gate's own `imp_permit_gate*` files pass. A glob that may expand to one of those names (at least three literal characters besides a `.py` suffix: `imp-p????t`, `i*-p*t`, `imp*`) asks by position: it passes only as an argument of a read or list tool (`ls`, `tree`, `stat`, `file`, `du`, `wc`, `cat`, `head`, `tail`, `grep`, `rg`, `fd`, `find`) named bare (not `./cat`, `PATH=. cat` or `env … cat`), that uses no run-a-program option (`find -exec/-ok`, `fd -x/-X`, `rg --pre`), is not inside `$(…)`/`<(…)` and holds none in that argument, writes to no file but `/dev/null`, duplicates onto no fd but 1 and 2, and pipes only into those tools or `sort` (without `-o`)/`uniq` (one operand at most)/`cut`/`tr`/`column`/`nl` (`ls imp*`, `rg -g '*mit*' x`, `find … -name 'imp-p*'` pass). As a command word, an operand of `python3`/`bash`/`source`/`.`/`xargs`, a `cp`/`mv`/`tee`/redirect target, a `for` list, `-c` code, a heredoc or an argument of any other tool it asks. `*`, `*.py`, `i*` or `???-??????` pass everywhere. Names built at run time and `find -regex` patterns are not recognised |
| Forced worktree removal | `git worktree remove --force` is denied with a pointer to the plain form, so git refuses when the worktree has local changes |
| Recursive `rm` | the agent-only `rm` moves targets to `~/.Trash/agent-trash-<time>/<absolute path>`. Paths under `$TMPDIR` or starting with `/tmp/claude` (`/tmp/claude-501/…`), targets named `node_modules`, `.venv`, `target` or `__pycache__`, and anything inside a `node_modules`, `.venv` or `__pycache__` directory are deleted for real; only the resolved location counts (parent symlinks and `..` resolved as the kernel does), so a symlink in scratch or `node_modules` that leads into a project goes to the Trash. Every operand that climbs with `..`, and a symlink operand written with a trailing slash (which `rm` would follow into its target), goes to the Trash; a symlink operand moves as the link, leaving its target in place. Operands ending in `.` or `..` are refused as `rm` does, and so are `/`, `$HOME` and system roots; an operand under an ancestor moved in the same call is skipped; a failed move deletes nothing |

Prod names live in `prod-targets.toml` (installed to
`~/.config/agent-guard/prod-targets.toml`). A missing or invalid list makes every
call ask.

## Boundary

Only static words in the visible command are classified, and only common entry
points are recognised; an unrecognised form passes. Text that merely mentions a
command does not match, but a command built at run time where the decision depends
on it asks. This guards against an honest agent drifting, not against deliberate
evasion: `/bin/rm`, scripts written to disk and run later, other languages, aliases
and dynamic executables are out of scope. Syntax the parser cannot read is left to
Bashka's guard, which denies it. A hook failure asks instead of crashing, so
`onFailure: block` only applies when the executable cannot start.

Where a form is ambiguous the hook asks rather than guesses: a `cd` or export inside a
function body, a `cd` into a missing directory, a repository named only at run time.
Known gaps that remain by design: options of commands not listed above are not
parsed for hidden writes on prod hosts beyond the read-only list, cloud CLIs other
than `aws` use a list of mutating verbs, and prod is recognised only by the names in
`prod-targets.toml` and the channels in the table.

## Registration

home-manager installs the files. Hook registration is by hand in
`~/.config/claude/settings.json`, after a switch has installed the executables
(`onFailure: block` stops every Bash call while the PreToolUse executable is
missing):

```json
"PreToolUse": [
  {
    "matcher": "Bash|Edit|Write|MultiEdit|NotebookEdit|mcp__.*",
    "hooks": [
      {
        "type": "command",
        "command": "/Users/charles/.config/agent-guard/pre-tool-use",
        "timeout": 10,
        "onFailure": "block"
      }
    ]
  }
],
"SessionStart": [
  {
    "hooks": [
      {
        "type": "command",
        "command": "/Users/charles/.config/agent-guard/session-start",
        "timeout": 5
      }
    ]
  }
]
```

The `rm` move needs `~/.Trash` in `sandbox.filesystem.allowWrite`. Measured on
Claude Code 2.1.332: a PreToolUse `ask` still prompts in `bypassPermissions`, and a
SessionStart hook's `export PATH=…` in `$CLAUDE_ENV_FILE` reaches later Bash calls.

## Tests

```sh
bats tests/apps/agent-guard.bats
```

The suite builds the module into a task-owned directory under `~/.cache` (outside
`/tmp/claude*`, which the agent `rm` treats as scratch) and uses synthetic git
repositories only.
