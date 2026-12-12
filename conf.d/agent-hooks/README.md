# agent-hooks

Claude Code hooks adapted from
[GGGODLIN/gggodlin-cc-harness](https://github.com/GGGODLIN/gggodlin-cc-harness)
(commit `7343944`, MIT). Each file names its upstream source on its first line. The
changes are the paths below; in the code-search gate, extra roots and the cwd check; and
`skill-install-scan`, rewritten to watch `skills add` / `claude plugin install` instead of
upstream's git-author check.

| Hook | Event / matcher | Type | What it does |
|---|---|---|---|
| `cd-cwd-nudge` | PreToolUse `Bash` | reminder | Relative `cd` keeps the Bash tool's cwd for later calls; adds a reminder. |
| `read-image-shrink` | PreToolUse `Read` | rewrite (Darwin) | Reads a copy of an image over 150 KB with a long edge above 1568 px, shrunk with `sips`. |
| `dotenv-read-gate` | PreToolUse `Read\|Bash` | deny | Blocks printing `.env`-style files; listing key names and grepping non-secret keys pass. Only reading contents counts: `echo`/`printf` (also redirected, `echo '.env*' >> .gitignore`), the values of exclusion options (`--exclude`, `--exclude-dir`, `rg -g '!.env*'`, `--glob '!…'`, `fd -E`; only in that option's own pipeline stage, so `fd x \| grep -E . .env` is denied) and name listings (`ls`, `find`, `fd` without `-x`/`-X`/`--exec`) pass. |
| `code-search-root-gate` | PreToolUse `Bash` | deny | Blocks recursive search of `/`, `~`, `~/.config` or the Claude config dir without excluding `projects/`, and recursive bare `grep` (Claude Code's ugrep shim skips ignored files). |
| `always-on-size-gate` | PreToolUse `Write\|Edit\|MultiEdit` | deny | Blocks growing the global `CLAUDE.md` (in `$CLAUDE_CONFIG_DIR`) past 10240 bytes, or `rules/{common,external}/*.md` past 9728 bytes each or 46080 in total. Shrinking or same-size edits always pass; `<!-- size-gate-suppress: reason -->` in the new text passes once and is logged. |
| `skill-description-gate` | PostToolUse `Write\|Edit` | feedback (exit 2) | After a `*/skills/*/SKILL.md` write: a description under 40 characters is always sent back; a missing "Use when…", a missing "Do not use…" or one over 600 characters is sent back unless `<!-- desc-audit-suppress: field — reason -->` sits in the first 15 body lines. |
| `skill-install-scan` | PostToolUse `Bash\|Write\|Edit` | context | After `skills add` of a third-party source, `claude plugin install` / `marketplace add`, or a write into an installed skill, command or agent, asks for a four-class soft-injection scan before use. Own skills (`~/.config/home-manager/skills`) are skipped. |
| `gate-authoring-nudge` | PostToolUse `Edit\|Write\|MultiEdit` | context | Once per session, on editing hook sources (`conf.d/{bashka,agent-guard,agent-hooks,git-hooks}`, `.claude/hooks`), points to the `gate-authoring` skill unless it is already loaded. |
| `imp-contract preflight` | PreToolUse `Write\|Edit\|MultiEdit\|NotebookEdit` | context | In a repository with `.imp.toml`, once per session per Contract, names the Contract whose `covers` match the file about to change, its tests and `mise run imp:run <id>`. |
| `imp-contract pending` | PostToolUse `Write\|Edit\|MultiEdit\|NotebookEdit` | feedback + context | Adds those Contracts to the session's pending list; after an edit to `docs/contract/*.md` or `.imp.toml`, sends `mise run imp:check` errors back. When a Contract passes and its frontmatter changed since the session last looked, `mise run imp:blast` (sem, adapted from upstream `sem-plan-blast-radius`) lists callers outside its `covers` and the covered files sem cannot see. Once per session per Contract, it also points to the `contract-review` skill. |
| `imp-contract stop` | Stop | block (reminder) | Blocks stopping while a pending Contract with tests has no receipt `mise run imp:verify` accepts, listing the `imp:run` commands. Releases, with an audit line, on the 3rd stop with the same missing set, the 6th block in a session, or any mise or imp error. |
| `imp-permit-gate` | PreToolUse `Write\|Edit\|MultiEdit` | deny | In a repository with `.imp.toml`, an edit to `docs/contract/<id>.md` or `.imp.toml` that `mise run imp:weakens` calls loosening (a test or covers glob removed, id changed, owner added, approvals lowered, a `[[tests]]` entry changed, a `phase.ignore` pattern added) is denied unless the user issued a permit with `imp-permit`; the deny message gives the exact command. A permit is bound to the session, repository and target, expires after 30 minutes and allows one edit. When `imp:weakens` cannot decide, the edit is denied. Targets are matched by file identity (another letter case, a hard link or a symlinked directory is the same file) against every ancestor with `.imp.toml`; creating or editing an `.imp.toml` or `.git` below an imp root (other than the root's own) asks first. |
| `model-routing-gate` | PreToolUse `Agent\|Task\|Workflow` | deny | A general-purpose subagent (also when no type is given) must name `model`; a `fable` model on any subagent type needs `<fable-ok: reason>` and a fork (always the main model) `<fork-ok: reason>` in the description. A Workflow script's `agent()` whose options object names neither `model` nor `agentType` is denied with its line numbers, and one whose `model` is a string literal naming fable needs `<fable-ok: reason>` in the call or the Workflow description. Options passed in a variable, a model held in a variable or any expression other than a plain string literal, and a fable model set in an agent definition file are not checked. The deny message carries the model rule. |
| `model-drift-watch` | UserPromptSubmit | message | The first time a resolved model id answers (an alias moved to a new version), tells the user once. |
| `session-limit-nudge` | PostToolUse (all) | context + message | When the 5-hour usage the statusline caches reaches 90%, tells the user the number and the agent to checkpoint and ask before large fan-outs, once per session and window. |
| `api-error-auto-continue` | StopFailure, Stop, SessionEnd, UserPromptSubmit | Rex action | After a retryable API error (`server_error`, `overloaded`, a cut stream, a relay's mid-stream overload, upstream 429), asks Rex's `agent_auto_continue` action to type the continue text into this pane; text, delay, cap (per Claude Code session) and on/off live in `modules/apps/rex/init.lua`. The text goes only to the same Claude Code process, still in the foreground and idle (or reporting error or done); a Stop, SessionEnd or the user's own prompt during the wait cancels it. Only in Rex and only for the interactive CLI. |
| `pr-review-report-write-gate` | PreToolUse `Write\|Edit\|MultiEdit` | deny | A final or evidence report of the `pr-review` skill (`pr-<N>-`, `local-<sha>-` or `set-<id>-review.md` / `.audit.md`) is denied anywhere: only `pr-review-report-projection.py` writes those. A draft (`*-review.audit.draft.md`) passes only at `~/.local/state/pr-review/reports/<repo>/` (sets in `<repo>/sets/`), lowercase. |
| `ask-explainer` | wraps a PreToolUse hook | annotation | Runs the wrapped hook unchanged; when it answers `ask`, appends a Haiku reading (what it does, what it touches, reversibility, risk) from `claude -p --safe-mode` to the dialog. Never changes a decision. |

The code-search gate points to `ccsi`
([GGGODLIN/cc-session-index](https://github.com/GGGODLIN/cc-session-index), MIT),
installed by mise (`modules/apps/mise.nix`). Its macOS index directory
`~/Library/Caches/cc-session-index` must be in the Claude sandbox `allowWrite` list.

## Registration

home-manager installs the files in `~/.config/agent-hooks/`. Register them by hand in
`~/.config/claude/settings.json` after a switch, so no hook points to a missing file:

```json
"PreToolUse": [
  { "matcher": "Bash", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/cd-cwd-nudge", "timeout": 5 },
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/code-search-root-gate", "timeout": 10 } ] },
  { "matcher": "Read|Bash", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/dotenv-read-gate", "timeout": 10 } ] },
  { "matcher": "Read", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/read-image-shrink", "timeout": 30 } ] },
  { "matcher": "Write|Edit|MultiEdit", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/always-on-size-gate", "timeout": 10 } ] },
  { "matcher": "Write|Edit|MultiEdit|NotebookEdit", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/imp-contract preflight", "timeout": 30 } ] },
  { "matcher": "Write|Edit|MultiEdit", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/imp-permit-gate", "timeout": 40 },
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/pr-review-report-write-gate", "timeout": 10 } ] },
  { "matcher": "Agent|Task|Workflow", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/model-routing-gate", "timeout": 10 } ] }
],
"UserPromptSubmit": [
  { "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/model-drift-watch", "timeout": 10 },
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/api-error-auto-continue prompt", "timeout": 10 } ] }
],
"StopFailure": [
  { "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/api-error-auto-continue failure", "timeout": 30 } ] }
],
"PostToolUse": [
  { "matcher": "Write|Edit|MultiEdit", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/skill-description-gate", "timeout": 10 },
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/gate-authoring-nudge", "timeout": 10 } ] },
  { "matcher": "Bash|Write|Edit|MultiEdit", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/skill-install-scan", "timeout": 10 } ] },
  { "matcher": "Write|Edit|MultiEdit|NotebookEdit", "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/imp-contract pending", "timeout": 75 } ] },
  { "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/session-limit-nudge", "timeout": 5 } ] }
],
"Stop": [
  { "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/imp-contract stop", "timeout": 90 },
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/api-error-auto-continue stop", "timeout": 30 } ] }
],
"SessionEnd": [
  { "hooks": [
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/api-error-auto-continue end", "timeout": 30 } ] }
]
```

`api-error-auto-continue` needs all four entries: without `prompt` a continue the user already
typed by hand is still sent when the wait ends, and without `end` a `/clear` during the wait
lets the text reach the new session.

`ask-explainer` takes the wrapped hook's argv, so it replaces that hook's command; raise
the timeout to cover the 12-second model call:

```json
{ "type": "command", "command": "/Users/charles/.config/agent-hooks/ask-explainer /Users/charles/.config/agent-guard/pre-tool-use", "timeout": 30 }
```

`gate-authoring-nudge` points to the `gate-authoring` skill in `skills/`, installed with
`mise run skills:install`.

## Turning one off

| Hook | Switch |
|---|---|
| `cd-cwd-nudge` | `touch ~/.local/state/agent-hooks/cd-cwd-nudge.disabled` |
| `read-image-shrink` | `touch ~/.local/state/read-image-shrink/disabled` |
| `dotenv-read-gate` | `touch ~/.local/state/agent-hooks/dotenv-read-gate.off`, or `DOTENV_READ_GATE_OFF=1` |
| `code-search-root-gate` | `CODE_SEARCH_GATE_DISABLE=1` in Claude Code's environment |
| `always-on-size-gate` | `touch ~/.local/state/agent-hooks/always-on-size-gate.disabled`, or `ALWAYS_ON_SIZE_GATE_DISABLE=1`; caps via `ALWAYS_ON_SIZE_GATE_{CLAUDE,RULE,TOTAL}_CAP` |
| `skill-description-gate` | `touch ~/.local/state/agent-hooks/skill-description-gate.disabled` |
| `skill-install-scan` | `touch ~/.local/state/agent-hooks/skill-install-scan.disabled` |
| `gate-authoring-nudge` | `touch ~/.local/state/agent-hooks/gate-authoring-nudge.disabled` |
| `ask-explainer` | `touch ~/.local/state/agent-hooks/ask-explainer.disabled` (decisions pass through unread) |
| `imp-permit-gate` | `touch ~/.local/state/agent-hooks/imp-permit-gate.disabled`, or `IMP_PERMIT_GATE_DISABLE=1`; one edit at a time: `~/.config/agent-hooks/imp-permit --session <id> --repo <root> <contract id or .imp.toml>` (`--minutes`, default 30) |
| `model-routing-gate` | `touch ~/.local/state/agent-hooks/model-routing-gate.disabled`, or `MODEL_ROUTING_GATE_DISABLE=1`; one Workflow line: `// workflow-routing-gate-ignore` |
| `model-drift-watch` | `touch ~/.local/state/agent-hooks/model-drift-watch.disabled` |
| `session-limit-nudge` | `touch ~/.local/state/agent-hooks/session-limit-nudge.disabled`; threshold `SESSION_LIMIT_NUDGE_THRESHOLD` (90), cache age `SESSION_LIMIT_NUDGE_MAX_AGE` (900 s) |
| `pr-review-report-write-gate` | `touch ~/.local/state/agent-hooks/pr-review-report-write-gate.disabled`, or `PR_REVIEW_REPORT_WRITE_GATE_DISABLE=1`; report root `PR_REVIEW_REPORT_ROOT` |
| `api-error-auto-continue` | `touch ~/.local/state/agent-hooks/api-error-auto-continue.disabled`, or `enabled = false` in `modules/apps/rex/init.lua` |
| `imp-contract` | `touch ~/.local/state/agent-hooks/imp-contract.disabled`, or `IMP_CONTRACT_DISABLE=1`; limits via `IMP_CONTRACT_{SAME,TOTAL}_LIMIT` (3, 6), mise timeout via `IMP_CONTRACT_TIMEOUT` (20 s; Stop uses three times it); only the `imp:blast` note: `touch ~/.local/state/agent-hooks/imp-blast.disabled`, or `IMP_BLAST_DISABLE=1`; scan budget `IMP_BLAST_BUDGET` (15 s); only the `contract-review` pointer: `touch ~/.local/state/agent-hooks/imp-review-nudge.disabled`, or `IMP_REVIEW_NUDGE_DISABLE=1` |

Deny events are logged without secret values to
`~/.local/state/agent-hooks/*-audit.jsonl`; the size gate logs every in-scope write to
`always-on-size-gate.jsonl`, and `ask-explainer.log` keeps the last 500 readings (input
masked and cut to 200 characters). `imp-contract.jsonl` records each Stop release, and
`imp-contract/<session>.json` holds a session's reminders and pending Contracts.
`imp-permit-gate.jsonl` records each deny, each ask and each permit used; unused permits sit in
`imp-permits/`.

## Not adopted from upstream

| Hook | Why |
|---|---|
| `T2-routing-gate`, `fable-gate` | Built around the author's `routed-*` agents, review permits and Herdr; `model-routing-gate` keeps the rule (a subagent names its model) and reads no main-model state. |
| `gpt-convergence-reminder`, `subagent-text-toolcall-nudge` | Claude Code here runs Claude models only; both target GPT or other vendors' models. |
| `workflow-monitor-nudge` | Points to the author's `/workflow-monitor` quota guard; revisit with the commands. |
| `contract-test-preflight-gate`, `contract-test-receipt-gate` | Need `scripts/contract-test-helper.sh` and `scripts/contract-test-run`, which the upstream repository has never published. `imp-contract` covers the same ground with imp Contracts: `covers` and `run` in charliie-dev/meta's checker, receipts from `imp:run`. |
| `agent-contract-validator-gate`, `agent-contract-gate-permit` | Validate the author's `agents/`, skill and hook contracts in a git-tracked `~/.claude`; the config dir here is not a repository and has no `agents/`. Its dirty-worktree rule allows only `--ff-only` merges, which conflicts with the `--no-ff` rule of `main-pre-push`. |
| `herdr-worker-stop-gate` | Checks that a Herdr orchestrator session has collected its worker panes before it stops. Herdr is not used (Rex is), and no flow here has an orchestrator collect results from worker panes; `handoff` passes work on for good. |
| `sem-plan-blast-radius` | Watches openspec `tasks.md` plans, which nothing here writes; the same sem impact scan runs on Contracts instead, in `imp-contract pending`. |
| `matt-tdd-gate`, `ticket-yagni`, `review-spec-*`, `pr-review-*` | Gates for upstream's `implement`, `to-tickets`, `/review-spec` and `/pr-review` flows; each comes in with its flow, if adopted. |
| `skill-verify-once-gate` | Limits re-dispatching the `skill-verify-auditor` agent, which needs that agent, the `review-method` skill and Self-Verify sections in skills; revisit with the agents and skills. |

## Scope

The gates match common command shapes, not full shell semantics. They also match text
that only mentions such a command (heredoc bodies, test payloads); write that content
with the Write or Edit tool instead. `.env` files are not in the sandbox or permission
deny lists: this gate is what keeps their values out of the transcript, so register it
before removing those rules.

## License

The adapted hook files are under the upstream MIT license in [LICENSE](LICENSE)
(Copyright (c) 2026 GGGODLIN). The `gate-authoring` skill carries its own
`skills/gate-authoring/LICENSE`.
