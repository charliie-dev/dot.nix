# agent-hooks

Claude Code hooks adapted from
[GGGODLIN/gggodlin-cc-harness](https://github.com/GGGODLIN/gggodlin-cc-harness)
(commit `7343944`, MIT). Each file names its upstream source on its first line. The
changes are the paths below, and in the code-search gate, extra roots and the cwd check.

| Hook | Event / matcher | Type | What it does |
|---|---|---|---|
| `cd-cwd-nudge` | PreToolUse `Bash` | reminder | Relative `cd` keeps the Bash tool's cwd for later calls; adds a reminder. |
| `read-image-shrink` | PreToolUse `Read` | rewrite (Darwin) | Reads a copy of an image over 150 KB with a long edge above 1568 px, shrunk with `sips`. |
| `dotenv-read-gate` | PreToolUse `Read\|Bash` | deny | Blocks printing `.env`-style files; listing key names and grepping non-secret keys pass. |
| `code-search-root-gate` | PreToolUse `Bash` | deny | Blocks recursive search of `/`, `~`, `~/.config` or the Claude config dir without excluding `projects/`, and recursive bare `grep` (Claude Code's ugrep shim skips ignored files). |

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
    { "type": "command", "command": "/Users/charles/.config/agent-hooks/read-image-shrink", "timeout": 30 } ] }
]
```

## Turning one off

| Hook | Switch |
|---|---|
| `cd-cwd-nudge` | `touch ~/.local/state/agent-hooks/cd-cwd-nudge.disabled` |
| `read-image-shrink` | `touch ~/.local/state/read-image-shrink/disabled` |
| `dotenv-read-gate` | `touch ~/.local/state/agent-hooks/dotenv-read-gate.off`, or `DOTENV_READ_GATE_OFF=1` |
| `code-search-root-gate` | `CODE_SEARCH_GATE_DISABLE=1` in Claude Code's environment |

Deny events are logged without secret values to
`~/.local/state/agent-hooks/*-audit.jsonl`.

## Scope

The gates match common command shapes, not full shell semantics. They also match text
that only mentions such a command (heredoc bodies, test payloads); write that content
with the Write or Edit tool instead. `.env` files are not in the sandbox or permission
deny lists: this gate is what keeps their values out of the transcript, so register it
before removing those rules.

## License

The adapted hook files are under the upstream MIT license in [LICENSE](LICENSE)
(Copyright (c) 2026 GGGODLIN).
