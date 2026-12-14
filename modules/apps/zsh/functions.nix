{
  lib,
  enableSecrets ? false,
  ...
}:

{
  sessionVariables = {
    # batman must run in pager mode when invoked by man(1); otherwise it enters
    # its fzf-search branch and discards stdin.
    MANPAGER = "env BATMAN_IS_BEING_MANPAGER=yes batman";
    MANROFFOPT = "-c";
  };

  siteFunctions = {
    bathelp = ''
      sed 's/.\x08//g' | bat --plain --language=help --strip-ansi=always
    '';

    help = ''
      "$@" --help 2>&1 | bathelp
    '';

    open-default = ''
      if [[ "$OSTYPE" == darwin* ]] && (( $+commands[open] )); then
        command open "$@"
      elif (( $+commands[xdg-open] )); then
        command xdg-open "$@"
      elif (( $+commands[gio] )); then
        command gio open "$@"
      elif (( $+commands[open] )); then
        command open "$@"
      else
        print -u2 -- "open-default: no supported opener found"
        return 127
      fi
    '';

    clipcopy = ''
      if (( $+commands[pbcopy] )); then
        command pbcopy
      elif [[ -n "''${WAYLAND_DISPLAY:-}" ]] && (( $+commands[wl-copy] )); then
        command wl-copy
      elif (( $+commands[xclip] )); then
        command xclip -selection clipboard
      elif (( $+commands[xsel] )); then
        command xsel --clipboard --input
      else
        print -u2 -- "clipcopy: no supported clipboard command found"
        return 127
      fi
    '';

    zsh-list-on-chpwd = ''
      command ls -a
      return 0
    '';

    wdym = ''
      echo -n "$1 means: " && grep -i "^$1\`" <(
        curl -fsSL https://raw.githubusercontent.com/Ashpex/Slang-Word/master/slang.txt
      ) | awk -F'`' '{ print $2 }'
    '';

    mr = ''
      local name="$1"
      local cmd
      [[ -z "$name" ]] && {
        echo "usage: mr <task|shell-alias> [args...]"
        return 1
      }
      shift

      if mise tasks ls --no-header 2>/dev/null | awk '{print $1}' | grep -qx "$name"; then
        print -s "mise run $name $*"
        mise run "$name" "$@"
      elif cmd=$(mise shell-alias get "$name" 2>/dev/null); then
        print -s "$name $*"
        eval "$cmd ''${(q)@}"
      else
        echo "mr: unknown task or shell-alias: $name" >&2
        return 1
      fi
    '';

    _mr = ''
      local -a tnames tdisp anames adisp
      local line name rest expl
      local sep=$'\t'

      for line in ''${(f)"$(mise tasks ls --no-header 2>/dev/null | awk '{
          match($0, /[[:space:]]+/)
          print substr($0,1,RSTART-1) "\t" substr($0,RSTART+RLENGTH)
      }')"}; do
        name=''${line%%$sep*}
        rest=''${line#*$sep}
        tnames+=("$name")
        tdisp+=("''${(r:28:)name} -- $rest")
      done

      for line in ''${(f)"$(mise shell-alias ls --no-header 2>/dev/null | awk '{
          match($0, /[[:space:]]+/)
          print substr($0,1,RSTART-1) "\t" substr($0,RSTART+RLENGTH)
      }')"}; do
        name=''${line%%$sep*}
        rest=''${line#*$sep}
        anames+=("$name")
        adisp+=("''${(r:28:)name} -- shell-alias→ $rest")
      done

      (( ''${#tnames} )) && _wanted tasks expl 'task' compadd -ld tdisp -a tnames
      (( ''${#anames} )) && _wanted aliases expl 'shell-alias' compadd -ld adisp -a anames
    '';

    # Three states: 0 truthy, 1 falsy, 2 unrecognised (with a message). Claude Code
    # trims with JavaScript trim(), which also strips NBSP, BOM and other Unicode
    # spaces; zsh trims ASCII whitespace only, and anything it cannot classify is
    # refused rather than read as false, which would let `claude` fall through to
    # plain `command claude` with ambient AWS credentials while Claude Code itself
    # still reads the value as true.
    _cct_enabled = ''
      setopt localoptions extendedglob
      local value="''${1:-}" space=$' \t\n\v\f\r'
      value="''${value##[$space]##}"
      value="''${value%%[$space]##}"
      case "''${value:l}" in
        1|true|yes|on) return 0 ;;
        ""|0|false|no|off) return 1 ;;
        *)
          print -u2 -- "claude: ''${2:-value} is neither 1/true/yes/on nor empty/0/false/no/off; unset or fix it"
          return 2
          ;;
      esac
    '';

    _cct_current = ''
      if _cct_enabled "''${CLAUDE_CODE_USE_VERTEX:-}" CLAUDE_CODE_USE_VERTEX; then
        echo "vertex"
      elif _cct_enabled "''${CLAUDE_CODE_USE_BEDROCK:-}" CLAUDE_CODE_USE_BEDROCK; then
        echo "bedrock"
      elif _cct_enabled "''${CLAUDE_CODE_USE_FOUNDRY:-}" CLAUDE_CODE_USE_FOUNDRY; then
        echo "azure"
      else
        echo "team"
      fi
    '';

    claude-code-toggle = ''
      local choice="$1"
      local current
      current=$(_cct_current)

      if [[ -z "$choice" ]]; then
        if command -v gum &>/dev/null; then
          choice=$(gum choose \
            --header "Claude backend (current: $current)" \
            "team" "vertex" "bedrock" "azure")
        else
          echo "current: $current" >&2
          echo "usage: cct <team|vertex|bedrock|azure>" >&2
          return 1
        fi
      fi

      [[ -z "$choice" ]] && return 0
      unset CLAUDE_CODE_USE_VERTEX CLAUDE_CODE_USE_BEDROCK CLAUDE_CODE_USE_FOUNDRY

      case "$choice" in
        team) echo "→ Team Plan mode" ;;
        vertex)
          export CLAUDE_CODE_USE_VERTEX=1
          echo "→ Vertex AI mode"
          ;;
        bedrock)
          export CLAUDE_CODE_USE_BEDROCK=1
          echo "→ Amazon Bedrock mode"
          ;;
        azure)
          export CLAUDE_CODE_USE_FOUNDRY=1
          echo "→ Microsoft Foundry mode"
          ;;
        *)
          echo "cct: unknown backend '$choice'" >&2
          echo "backends: team, vertex, bedrock, azure" >&2
          return 1
          ;;
      esac
    '';

    grok = ''
      command grok-azure "$@"
    '';

    # macOS sessions leave out Grep and Glob unless --allowedTools names them (either
    # one restores both; both are named so this does not rest on that), and a settings
    # allow rule does not restore them. Subcommands (mcp, plugin, doctor)
    # accept the flag unchanged. The = form keeps the variadic flag from swallowing a
    # positional prompt.
    claude = ''
      ${lib.optionalString enableSecrets ''
        local bedrock=0
        _cct_enabled "''${CLAUDE_CODE_USE_BEDROCK:-}" CLAUDE_CODE_USE_BEDROCK || bedrock=$?
        case $bedrock in
          0)
            command claude-bedrock --allowedTools=Grep,Glob "$@"
            return $?
            ;;
          2) return 2 ;;
        esac
      ''}
      command claude --allowedTools=Grep,Glob "$@"
    '';

    # skipDangerousModePermissionPrompt suppresses the workspace-trust dialog,
    # and Claude Code silently disables statusline + hooks in untrusted
    # workspaces (anthropics/claude-code#34608). Mark $PWD trusted up front —
    # the same write the dialog would have made — but only when the folder brings
    # no project config: trust lets a repo's hooks, env and MCP servers run with
    # the Bedrock bearer in their env. Claude Code 2.1.346 reads
    # .claude/settings{,.local}.json from the launch folder only (not the git
    # toplevel) and .mcp.json from the launch folder and every ancestor.
    cc = ''
      local cfg="''${CLAUDE_CONFIG_DIR:-$HOME/.config/claude}/.claude.json"
      local dir=$PWD found= candidate
      for candidate in "$PWD/.claude/settings.json" "$PWD/.claude/settings.local.json"; do
        [[ -e "$candidate" || -L "$candidate" ]] && { found=$candidate; break; }
      done
      while [[ -z "$found" ]]; do
        [[ -e "$dir/.mcp.json" || -L "$dir/.mcp.json" ]] && found="$dir/.mcp.json"
        [[ "$dir" == / ]] && break
        dir=''${dir:h}
      done
      if [[ -f "$cfg" ]] && ! jq -e --arg p "$PWD" \
          '.projects[$p].hasTrustDialogAccepted == true' "$cfg" >/dev/null 2>&1; then
        if [[ -n "$found" ]]; then
          print -u2 -- "cc: not pre-trusting $PWD because $found exists; answer Claude's trust dialog"
        else
          jq --arg p "$PWD" \
            '.projects[$p] = ((.projects[$p] // {}) + {hasTrustDialogAccepted: true})' \
            "$cfg" > "$cfg.tmp" && command mv "$cfg.tmp" "$cfg" || command rm -f "$cfg.tmp"
        fi
      fi
      claude "$@"
    '';

    # Codex trust lookup is an exact-key match on cwd / git repo root — parent
    # directory entries never inherit, and --yolo doesn't bypass the first-run
    # trust prompt or project-local .codex gating (verified in codex-rs 0.149.0
    # config_toml.rs get_active_project). Seed the repo-root entry codex itself
    # would write on accepting the prompt.
    cdx = ''
      local root rc
      root=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)
      if [[ "$root" == */.git ]]; then
        root="''${root%/.git}"  # main repo root (normal repo and linked worktree)
      else
        # submodule / separate-git-dir / bare / non-git: current tree's toplevel, else cwd
        root=$(git rev-parse --path-format=absolute --show-toplevel 2>/dev/null)
        [[ -z "$root" ]] && root=$PWD
      fi
      local cfg="''${CODEX_HOME:-$HOME/.codex}/config.toml"
      if [[ -f "$cfg" ]]; then
        # TOML-aware existence check (grep on one textual rendering can miss
        # quote/indent variants and append a duplicate table, which makes codex
        # reject the whole config): 0=present, 1=absent, 2=unreadable (leave alone)
        python3 -c '
      import sys
      try:
          import tomllib
          with open(sys.argv[1], "rb") as f:
              data = tomllib.load(f)
      except Exception:
          sys.exit(2)
      sys.exit(0 if sys.argv[2] in data.get("projects", {}) else 1)
      ' "$cfg" "$root" 2>/dev/null
        rc=$?
        if (( rc == 1 )); then
          local esc="''${root//\\/\\\\}"
          esc="''${esc//\"/\\\"}"  # escape for a TOML basic-string key
          printf '\n[projects."%s"]\ntrust_level = "trusted"\n' "$esc" >> "$cfg"
        fi
      fi
      codex --dangerously-bypass-approvals-and-sandbox "$@"
    '';
  };

  initContent = lib.mkOrder 1050 ''
    autoload -Uz add-zsh-hook
    add-zsh-hook chpwd zsh-list-on-chpwd
    compdef _mr mr
  '';
}
