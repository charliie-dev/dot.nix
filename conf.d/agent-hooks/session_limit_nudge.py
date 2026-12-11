# Adapted from GGGODLIN/gggodlin-cc-harness hooks/session-limit-nudge.sh (MIT, see README.md).
"""5 小時用量提醒（PostToolUse，所有工具）。

statusline（~/.config/claude/statusline.sh）把 Claude Code 給它的 rate_limits 寫進
${XDG_CACHE_HOME:-~/.cache}/agent-hooks/rate-limits.json；本 hook 讀這份快取，5 小時用量達門檻
（SESSION_LIMIT_NUDGE_THRESHOLD，預設 90%）時，每個 session 在同一個 5 小時窗口只提醒一次：
systemMessage 給使用者看數字，additionalContext 給 agent 靜態指示。不掛 watcher，也不暫停工作。

0. Threat model：提示型，判不出來就靜默放行。
- 明文不承諾：快取來自 statusline，statusline 沒跑（headless、`claude -p`）或超過
  SESSION_LIMIT_NUDGE_MAX_AGE 秒（預設 900）沒更新就不提醒；只看當前登入帳號的 5 小時窗口；
  非訂閱（API key、Bedrock、Vertex）的 session 沒有 rate_limits，快取不會出現。

1. Surface：Locked＝本檔（nix store）；Editable＝無；Append-only＝無；
   Human-controlled＝settings.json 註冊、~/.local/state/agent-hooks/session-limit-nudge.disabled。
   狀態：~/.local/state/agent-hooks/session-limit-nudge/<session>（已提醒的窗口）。
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import time
from pathlib import Path

THRESHOLD = 90.0
MAX_AGE = 900
_SESSION_RE = re.compile(r"[^A-Za-z0-9_-]")


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, ""))
    except ValueError:
        return default


def state_dir() -> Path:
    return Path(
        os.environ.get("SESSION_LIMIT_NUDGE_STATE_DIR")
        or os.path.expanduser("~/.local/state/agent-hooks")
    )


def cache_path() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(
        os.environ.get("SESSION_LIMIT_NUDGE_CACHE")
        or Path(base) / "agent-hooks" / "rate-limits.json"
    )


def read_regular(path: Path, limit: int = 4096) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        return f.read(limit).decode("utf-8", "replace")


def decide(payload: dict, now: float) -> dict | None:
    if payload.get("agent_id"):
        return None  # subagent tool calls: the main session gets the nudge
    raw = read_regular(cache_path())
    if raw is None:
        return None
    data = json.loads(raw)
    five = data.get("five_hour") or {}
    used, updated = five.get("used_percentage"), data.get("updated_at")
    if not isinstance(used, (int, float)) or not isinstance(updated, (int, float)):
        return None
    if now - updated > _float_env("SESSION_LIMIT_NUDGE_MAX_AGE", MAX_AGE):
        return None
    if used < _float_env("SESSION_LIMIT_NUDGE_THRESHOLD", THRESHOLD):
        return None
    window = str(five.get("resets_at") or "unknown")
    session = _SESSION_RE.sub("_", str(payload.get("session_id") or "unknown"))[:128]
    marker = state_dir() / "session-limit-nudge" / session
    if read_regular(marker) == window:
        return None
    marker.parent.mkdir(parents=True, exist_ok=True)
    tmp = marker.with_name(f".{session}.{os.getpid()}")
    tmp.write_text(window, encoding="utf-8")
    os.replace(tmp, marker)
    reset = ""
    if window.isdigit():
        reset = "，" + time.strftime("%H:%M", time.localtime(int(window))) + " 重設"
    return {
        "systemMessage": f"⏳ 5 小時用量已達 {used:g}%{reset}。",
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": (
                "session-limit-nudge：帳號 5 小時用量已過提醒門檻（數字已顯示給使用者）。"
                "長時間自主工作時，在下一個段落點收斂並記下進度；"
                "開大量 subagent 或 Workflow 之前先跟使用者確認。純互動對話可以忽略。"
            ),
        },
    }


def main() -> int:
    if (state_dir() / "session-limit-nudge.disabled").exists():
        return 0
    try:
        payload = json.load(sys.stdin)
        out = decide(payload, time.time()) if isinstance(payload, dict) else None
    except Exception:  # noqa: BLE001 - 提示型：出錯就靜默
        return 0
    if out:
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
