# shellcheck shell=bash
# Adapted from GGGODLIN/gggodlin-cc-harness hooks/gate-authoring-nudge.sh (MIT, see README.md).
# PostToolUse Edit|Write|MultiEdit hook — 編輯 hook／gate 原始碼時注入「先過 gate-authoring checklist」提醒。
# 路徑：home-manager 的 conf.d/{bashka,agent-guard,agent-hooks,git-hooks}/、Claude config dir 或
#   任一專案的 .claude/hooks/。
# 降噪：每個 session 只提醒一次（$TMPDIR marker），session 內已載入 gate-authoring skill 就不提醒。
# 提示型：讀不到 payload 就放行。
# Disable: touch ~/.local/state/agent-hooks/gate-authoring-nudge.disabled
set -uo pipefail

[ -n "${HOME:-}" ] && [ -e "$HOME/.local/state/agent-hooks/gate-authoring-nudge.disabled" ] && exit 0

INPUT=$(cat)
FILE=$(printf '%s' "$INPUT" | @jq@ -r '.tool_input.file_path // empty' 2>/dev/null) || exit 0
[ -n "$FILE" ] || exit 0

CONFIG="${CLAUDE_CONFIG_DIR:-${HOME:-}/.claude}"
case "$FILE" in
  */home-manager/conf.d/bashka/* | */home-manager/conf.d/agent-guard/* | \
    */home-manager/conf.d/agent-hooks/* | */home-manager/conf.d/git-hooks/* | \
    */.claude/hooks/* | "$CONFIG"/hooks/*) ;;
  *) exit 0 ;;
esac

SID=$(printf '%s' "$INPUT" | @jq@ -r '.session_id // "nosession"' 2>/dev/null) || exit 0
case "$SID" in
  *[!A-Za-z0-9._-]* | "") SID=nosession ;;
esac
MARK="${TMPDIR:-/tmp}/gate-authoring-nudge-$SID"
[ -e "$MARK" ] && exit 0
: >"$MARK" 2>/dev/null || exit 0

TRANSCRIPT=$(printf '%s' "$INPUT" | @jq@ -r '.transcript_path // empty' 2>/dev/null)
if [ -n "$TRANSCRIPT" ] && [ -f "$TRANSCRIPT" ] && grep -q '"skill":"gate-authoring"' "$TRANSCRIPT" 2>/dev/null; then
  exit 0
fi

@jq@ -cn '{hookSpecificOutput:{hookEventName:"PostToolUse", additionalContext:"⚠️ [gate-authoring-nudge] 你在改 hook／gate 的原始碼——若本次屬設計或修改 gate、hook 行為，先載入 gate-authoring skill 過 checklist（threat model、surface 四分表、四件 fixture、繞行場景表）再繼續；純 typo 或註解修改可忽略本提醒。"}}'
exit 0
