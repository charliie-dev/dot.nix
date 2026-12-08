# Adapted from GGGODLIN/gggodlin-cc-harness hooks/pr-review-report-write-gate.py (MIT, see README.md).
"""pr-review 報告寫入守門（PreToolUse Write|Edit|MultiEdit）。

pr-review 的定稿報告（`*-review.md`）與證據檔（`*-review.audit.md`）只能由 skill 的
`pr-review-report-projection.py` 驗證草稿後寫出；agent 只能寫草稿
（`*-review.audit.draft.md`），而且只能寫在報告根目錄的固定位置：

  <root>/<repo>/pr-<N>-review.audit.draft.md
  <root>/<repo>/local-<sha>-review.audit.draft.md
  <root>/<repo>/sets/set-<id>-review.audit.draft.md

<root> 是 `${XDG_STATE_HOME:-~/.local/state}/pr-review/reports`（env PR_REVIEW_REPORT_ROOT 可改）。

0. Threat model：
- 防漂移：誠實但貪快的 agent 跳過投影腳本，直接改寫定稿或證據檔，讓報告不再是驗證過的審查結果。
- 明文不承諾：
  1. 只看 Write/Edit/MultiEdit；用 Bash（cat >、python、cp）寫檔不攔。
  2. 只認檔名樣式；檔名改掉就不在範圍內（投影腳本也不會讀它）。
  3. 型別是「安全型」：路徑解不開一律 deny；payload 不是 JSON 或不是寫檔工具則放行（不是本 gate 的範圍）。

1. Surface 四分表：
| 類別 | 範圍 |
|---|---|
| Locked | 本檔（nix store）、skill 的 pr-review-report-projection.py |
| Editable | 報告根目錄下的草稿 `*-review.audit.draft.md` |
| Append-only | ~/.local/state/agent-hooks/pr-review-report-write-gate.jsonl（每次 deny） |
| Human-controlled | settings.json 註冊、~/.local/state/agent-hooks/pr-review-report-write-gate.disabled、env PR_REVIEW_REPORT_WRITE_GATE_DISABLE=1 |

Locked 面三路徑：
- bootstrap：home-manager switch 裝上本檔，再由人註冊；未註冊時 pr-review 照常運作，只是少了這層守門。
- update：改在 home-manager，commit + switch。
- recovery：建立 sentinel 或設 env 立即放行；或從 settings.json 移除。

4. 繞行場景表：
1. 用 Bash 寫定稿 → 不承諾（第 1 條）。
2. 大小寫變形（PR-3-Review.md）→ 以 casefold 比對，照樣 deny；草稿檔名不是原樣小寫時 deny。
3. 草稿寫到別的目錄或多一層目錄 → deny（DRAFT_REPORT_PATH）。
4. 經 symlink 把草稿路徑指到別處 → 以 resolve 後的實際路徑判斷位置。
5. 相對路徑 → 以 payload 的 cwd 補成絕對路徑；沒有 cwd 時放行（無法判斷位置，也不是定稿路徑的寫法）。
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import time
from pathlib import Path

WRITE_TOOLS = frozenset({"Write", "Edit", "MultiEdit"})
_ID = r"[a-z0-9._-]+"
_STEM = rf"(?:pr-\d+|local-[0-9a-f]{{12}}|set-{_ID})-review"
FINAL_RE = re.compile(rf"{_STEM}(?:\.audit)?\.md")
DRAFT_RE = re.compile(rf"{_STEM}\.audit\.draft\.md")


def state_dir() -> Path:
    return Path(
        os.environ.get("PR_REVIEW_REPORT_WRITE_GATE_STATE_DIR")
        or os.path.expanduser("~/.local/state/agent-hooks")
    )


def report_root() -> Path:
    explicit = os.environ.get("PR_REVIEW_REPORT_ROOT")
    if explicit:
        return Path(os.path.realpath(os.path.expanduser(explicit)))
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(os.path.realpath(base)) / "pr-review" / "reports"


def disabled() -> bool:
    return (
        os.environ.get("PR_REVIEW_REPORT_WRITE_GATE_DISABLE") == "1"
        or (state_dir() / "pr-review-report-write-gate.disabled").exists()
    )


def kind_of(name: str) -> tuple[str, bool] | None:
    """('final'|'draft', 檔名是否原樣小寫) 或 None（不是報告檔名）。"""
    folded = name.casefold()
    if DRAFT_RE.fullmatch(folded):
        return "draft", name == folded
    if FINAL_RE.fullmatch(folded):
        return "final", name == folded
    return None


def canonical_draft(path: Path, root: Path) -> bool:
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    name = parts[-1] if parts else ""
    if len(parts) == 2:
        return not name.startswith("set-")
    return len(parts) == 3 and parts[1] == "sets" and name.startswith("set-")


def audit(payload: dict, path: Path, code: str) -> None:
    log = state_dir() / "pr-review-report-write-gate.jsonl"
    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "session": str(payload.get("session_id") or ""),
        "tool": str(payload.get("tool_name") or ""),
        "path": str(path),
        "reason": code,
    }
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            log,
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
    except OSError:
        return
    try:
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
            os.write(fd, (json.dumps(row, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)


def deny(payload: dict, path: Path, code: str, reason: str) -> dict:
    audit(payload, path, code)
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"[pr-review-report-write-gate] {reason}",
        }
    }


def decide(payload: dict) -> dict | None:
    if payload.get("tool_name") not in WRITE_TOOLS:
        return None
    ti = payload.get("tool_input")
    fp = ti.get("file_path") if isinstance(ti, dict) else None
    if not isinstance(fp, str) or not fp:
        return None
    p = Path(fp)
    if not p.is_absolute():
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            return None
        p = Path(cwd) / p
    lexical = Path(os.path.abspath(p))
    found = kind_of(lexical.name)
    if found is None:
        return None
    kind, exact = found
    try:
        real = Path(os.path.realpath(lexical, strict=False))
    except (OSError, ValueError):
        return deny(
            payload,
            lexical,
            "REPORT_PATH_UNRESOLVED",
            "報告路徑解析失敗，不放行寫入。",
        )
    if kind == "final":
        return deny(
            payload,
            real,
            "FINAL_REPORT_PATH",
            "定稿報告與證據檔只能由 pr-review-report-projection.py 寫出；"
            "請寫草稿 *-review.audit.draft.md，再跑投影腳本。",
        )
    root = report_root()
    if not exact or not canonical_draft(real, root):
        return deny(
            payload,
            real,
            "DRAFT_REPORT_PATH",
            f"草稿只能寫在 {root}/<repo>/（多目標在 <repo>/sets/），檔名用小寫。",
        )
    return None


def main() -> int:
    if disabled():
        return 0
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    if not isinstance(payload, dict):
        return 0
    out = decide(payload)
    if out is not None:
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
