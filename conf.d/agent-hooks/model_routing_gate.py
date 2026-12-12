# Workflow script parsing adapted from GGGODLIN/gggodlin-cc-harness hooks/workflow-routing-gate.py
# (MIT, see README.md).
"""模型路由閘門（PreToolUse: Agent / Workflow）：派 subagent 要明寫模型，不默默繼承主模型。

- Agent：general-purpose（未給 subagent_type 也算）沒有 `model` → deny。任何 subagent_type
  （fork 除外）的 `model` 是 fable 時，description 要有 `<fable-ok: 理由>`。fork 一律跑主模型
  （model 參數會被忽略），description 要有 `<fork-ok: 理由>` 說明為什麼需要繼承上下文。
  其他 subagent_type 沒寫 model 時用自己定義檔的模型，放行（定義檔本身寫 fable 不檢查）。
- Workflow：腳本裡的 agent() 不經過 Agent 的 hook；opts 物件字面值沒有 model、agentType 或 spread、
  或只有單一參數的呼叫 → deny，列出行號。opts 的 model 是含 fable 的字串字面值時，要在該呼叫
  （第一行到收尾那行）或 Workflow 的 description 寫 `<fable-ok: 理由>`。同一行寫
  `workflow-routing-gate-ignore` 可略過該行的兩項檢查。鍵名從遮掉字串與註解的文字裡找，
  鍵前的註解不會把鍵藏起來，只出現在註解或字串裡的 `model:` 也不算數。

0. Threat model：
- 防漂移的提示型偏嚴 gate：防誠實但健忘的 agent 漏寫模型，讓 subagent 以主模型（Opus／Fable）計價。
- 明文不承諾：
  1. 字串比對：不檢查選的模型對不對，只檢查有沒有寫；`<fable-ok>`／`<fork-ok>` 的理由只看長度。
  2. Workflow 的 opts 用變數、函式呼叫傳入時看不透，放行；`const a = agent; a(x)` 這類別名照過；
     model 值是變數、`${...}` 樣板、spread 或非純字面值的運算式（`hard ? 'fable' : 'opus'`、
     `'fable' as const`）帶進來的 fable 看不到，不做 fable 檢查；
     agentType 指向的定義檔若寫 fable 也不檢查。
  3. 判不出來（payload 缺欄位、讀不到腳本、解析例外）一律放行：誤攔會擋掉整個派工，代價高於漏攔。
  4. 也會攔到 prompt 裡只是「談論」agent() 的 workflow 腳本內容；那行加 ignore 註記即可。

1. Surface 四分表：
| 類別 | 範圍 |
|---|---|
| Locked | 本檔（nix store） |
| Editable | Agent 的 model／description、workflow 腳本 |
| Append-only | ~/.local/state/agent-hooks/model-routing-gate.jsonl（每次 deny） |
| Human-controlled | settings.json 註冊、~/.local/state/agent-hooks/model-routing-gate.disabled、env MODEL_ROUTING_GATE_DISABLE=1 |

Locked 面三路徑：bootstrap＝switch 後由人註冊；update＝home-manager commit + switch；
recovery＝sentinel 或 env（agent-guard 對 sentinel 寫入會 ask），或從 settings.json 移除。

4. 繞行場景表：
1. 寫 model 但選最貴的 → 只有 fable 要 `<fable-ok>`；opus 照過（規則在 deny 訊息，靠自律）。
   改派具名 subagent_type 再寫 model fable、或在 Workflow 的 agent() 寫字面值 fable → 同樣要
   `<fable-ok>`；Workflow 的 model 用變數傳入 → 不承諾（第 2 條）。
2. 改派 fork 繼承主模型 → 要 `<fork-ok: 理由>`，理由短於 8 字元仍擋。
3. Workflow 用變數傳 opts → 不承諾（第 2 條）。
4. 塞空洞的 `<fable-ok: xxxxxxxx>` → 不承諾語意；deny 訊息要求先問使用者。
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import time
from pathlib import Path

AGENT_TOOLS = frozenset({"Agent", "Task"})
MIN_REASON = 8
_MARKER = r"<{name}:\s*([^>]*)>"
IDENT_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_$")

RULE = (
    "選模型：判斷類（架構決策、審查、驗證、綜合多方結果）用 opus；實作、多檔修改、搜尋與整理用 sonnet；"
    "純格式轉換、翻譯、大量機械性分段用 haiku。fable 最貴，只在 opus 做不好且使用者同意時用，"
    "並在 description 加 `<fable-ok: 理由>`。"
)


def state_dir() -> Path:
    return Path(
        os.environ.get("MODEL_ROUTING_GATE_STATE_DIR")
        or os.path.expanduser("~/.local/state/agent-hooks")
    )


def disabled() -> bool:
    return (
        os.environ.get("MODEL_ROUTING_GATE_DISABLE") == "1"
        or (state_dir() / "model-routing-gate.disabled").exists()
    )


def marker_reason(text: str, name: str) -> str | None:
    m = re.search(_MARKER.format(name=re.escape(name)), text or "")
    return m.group(1).strip() if m else None


def deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def agent_decision(ti: dict) -> tuple[str, str] | None:
    """(rule id, message) when the Agent call should be denied."""
    kind = ti.get("subagent_type") or "general-purpose"
    desc = ti.get("description") if isinstance(ti.get("description"), str) else ""
    model = ti.get("model") if isinstance(ti.get("model"), str) else ""
    if kind == "fork":
        why = marker_reason(desc, "fork-ok")
        if why is None or len(why) < MIN_REASON:
            return "fork", (
                "[model-routing-gate] fork 一律跑主模型（model 參數會被忽略）。"
                "需要繼承目前對話上下文時，在 description 寫 `<fork-ok: 理由>`（至少 8 字元）；"
                "不需要時改派 general-purpose 並指定 model。" + RULE
            )
        return None
    # Any subagent_type honours an explicit model, so the fable rule comes before the type check.
    if "fable" in model.lower():
        why = marker_reason(desc, "fable-ok")
        if why is None or len(why) < MIN_REASON:
            return "fable", (
                "[model-routing-gate] model 是 fable。先問使用者同意，再在 description 寫 "
                "`<fable-ok: 理由>`（至少 8 字元）；否則改用 opus。" + RULE
            )
    if kind != "general-purpose":
        return None
    if not model.strip():
        return "missing-model", (
            "[model-routing-gate] general-purpose subagent 沒寫 model，會繼承主模型計價。"
            "在 Agent 呼叫加上 model 再送。" + RULE
        )
    return None


# ---- Workflow scripts (adapted from upstream) ----------------------------------------------


def code_mask(src: str) -> str:
    """src with every char inside strings and comments blanked; ${...} in templates stays code."""
    out = list(src)
    i, n = 0, len(src)
    stack: list[str] = []
    depth: list[int] = []
    while i < n:
        c = src[i]
        if stack and stack[-1] == "tpl":
            if c == "\\":
                out[i] = " "
                if i + 1 < n:
                    out[i + 1] = " "
                i += 2
                continue
            if c == "`":
                stack.pop()
                i += 1
                continue
            if c == "$" and i + 1 < n and src[i + 1] == "{":
                stack.append("expr")
                depth.append(0)
                i += 2
                continue
            out[i] = " "
            i += 1
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            j = n if j == -1 else j
            for k in range(i, j):
                out[k] = " "
            i = j
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            j = n if j == -1 else j + 2
            for k in range(i, j):
                if out[k] != "\n":
                    out[k] = " "
            i = j
            continue
        if c in ('"', "'"):
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            for k in range(i + 1, min(j, n)):
                out[k] = " "
            i = j + 1
            continue
        if c == "`":
            stack.append("tpl")
            i += 1
            continue
        if stack and stack[-1] == "expr":
            if c == "{":
                depth[-1] += 1
            elif c == "}":
                if depth[-1] == 0:
                    stack.pop()
                    depth.pop()
                    i += 1
                    continue
                depth[-1] -= 1
        i += 1
    return "".join(out)


def split_top_level_args(masked: str, start: int):
    spans, d, seg_start, i = [], 0, start, start
    while i < len(masked):
        c = masked[i]
        if c in "([{":
            d += 1
        elif c in ")]}":
            if d == 0:
                if c != ")":
                    return None
                spans.append((seg_start, i))
                return spans, i
            d -= 1
        elif c == "," and d == 0:
            spans.append((seg_start, i))
            seg_start = i + 1
        i += 1
    return None


def object_entries(
    src: str, masked: str, a: int, b: int
) -> list[tuple[str, str | None]]:
    """(key, value source) per top-level entry of the object literal at a..b; a spread is "...".

    Key and value bounds come from the masked text, so a comment before a key or after a value
    neither hides the key nor joins it; value is None for a shorthand or a spread.
    """
    end = masked.rfind("}", a, b)
    d, entry_start, spans = 0, a + 1, []
    for i in range(a + 1, end):
        c = masked[i]
        if c in "([{":
            d += 1
        elif c in ")]}":
            d -= 1
        elif c == "," and d == 0:
            spans.append((entry_start, i))
            entry_start = i + 1
    spans.append((entry_start, end))
    out: list[tuple[str, str | None]] = []
    for s0, s1 in spans:
        k = s0 + len(masked[s0:s1]) - len(masked[s0:s1].lstrip())
        if masked.startswith("...", k):
            out.append(("...", None))
            continue
        colon = masked.find(":", k, s1)
        stop = s1 if colon == -1 else colon
        key = src[k : k + len(masked[k:stop].rstrip())].strip("'\"`")
        if colon == -1:
            out.append((key, None))
            continue
        v0 = (
            colon
            + 1
            + len(masked[colon + 1 : s1])
            - len(masked[colon + 1 : s1].lstrip())
        )
        out.append((key, src[v0 : v0 + len(masked[v0:s1].rstrip())]))
    return out


def object_has_routing(src: str, masked: str, a: int, b: int) -> bool:
    return any(
        key in ("...", "model", "agentType")
        for key, _ in object_entries(src, masked, a, b)
    )


def literal_fable(value: str | None) -> bool:
    """A string-literal model value (no ${...}) that names fable; variables are not resolved."""
    if not value or len(value) < 2 or value[0] not in "'\"`" or value[-1] != value[0]:
        return False
    return "${" not in value and "fable" in value.lower()


def find_missing(src: str, fable: list[int] | None = None) -> list[int]:
    """1-indexed lines of agent() calls that provably name neither model nor agentType.

    fable, when given, collects the lines of calls whose literal model is fable and that carry no
    `<fable-ok: reason>` between the call's first line and the end of the line that closes it.
    """
    masked = code_mask(src)
    missing, i = [], 0
    while True:
        i = masked.find("agent", i)
        if i == -1:
            return missing
        prev = masked[i - 1] if i > 0 else ""
        j = i + 5
        while j < len(masked) and masked[j] in " \t":
            j += 1
        is_call = (
            j < len(masked)
            and masked[j] == "("
            and prev not in IDENT_CHARS
            and prev != "."
            and (i + 5 >= len(masked) or masked[i + 5] not in IDENT_CHARS)
        )
        if not is_call:
            i += 5
            continue
        parsed = split_top_level_args(masked, j + 1)
        if parsed is None:
            i = j + 1
            continue
        spans = [(a, b) for a, b in parsed[0] if masked[a:b].strip()]
        line = src.count("\n", 0, i) + 1
        line_start = src.rfind("\n", 0, i) + 1
        line_end = src.find("\n", i)
        if (
            "workflow-routing-gate-ignore"
            in src[line_start : len(src) if line_end == -1 else line_end]
        ):
            i = j + 1
            continue
        if len(spans) == 1:
            missing.append(line)
        elif len(spans) >= 2:
            a, b = spans[1]
            text = masked[a:b].strip()
            if text.startswith("{") and text.endswith("}"):
                lead = a + (len(masked[a:b]) - len(masked[a:b].lstrip()))
                if not object_has_routing(src, masked, lead, b):
                    missing.append(line)
                elif fable is not None and any(
                    key == "model" and literal_fable(value)
                    for key, value in object_entries(src, masked, lead, b)
                ):
                    close_end = src.find("\n", parsed[1])
                    span = src[line_start : len(src) if close_end == -1 else close_end]
                    why = marker_reason(span, "fable-ok")
                    if why is None or len(why) < MIN_REASON:
                        fable.append(line)
        i = j + 1


def workflow_dirs(cwd: str | None) -> list[Path]:
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    dirs = [Path(config) / "workflows"]
    if cwd:
        dirs.append(Path(cwd) / ".claude" / "workflows")
    return dirs


def load_script(ti: dict, cwd: str | None) -> tuple[str | None, str | None]:
    script = ti.get("script")
    if isinstance(script, str) and script:
        return script, "inline script"
    path = ti.get("scriptPath")
    if isinstance(path, str) and path:
        p = Path(path).expanduser()
        return p.read_text(encoding="utf-8"), str(p)
    name = ti.get("name")
    if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9._-]+", name):
        for d in workflow_dirs(cwd):
            p = d / f"{name}.js"
            if p.is_file():
                return p.read_text(encoding="utf-8"), str(p)
    return None, None


def workflow_decision(ti: dict, cwd: str | None) -> tuple[str, str] | None:
    src, origin = load_script(ti, cwd)
    if src is None:
        return None
    fable: list[int] = []
    missing = find_missing(src, fable)
    desc = ti.get("description") if isinstance(ti.get("description"), str) else ""
    why = marker_reason(desc, "fable-ok")
    if why is not None and len(why) >= MIN_REASON:
        fable = []
    if not missing and fable:
        lines = ", ".join(str(n) for n in fable[:10])
        more = f"（另 {len(fable) - 10} 處）" if len(fable) > 10 else ""
        return "workflow-fable", (
            "[model-routing-gate] 這支 workflow 有 agent() 的 model 是 fable。先問使用者同意，"
            "再在該 agent() 呼叫的行內（或 Workflow 的 description）寫 `<fable-ok: 理由>`"
            "（至少 8 字元）；否則改用 opus。"
            + RULE
            + f"來源：{origin}；行號：{lines}{more}"
        )
    if not missing:
        return None
    lines = ", ".join(str(n) for n in missing[:10])
    more = f"（另 {len(missing) - 10} 處）" if len(missing) > 10 else ""
    return "workflow", (
        "[model-routing-gate] 這支 workflow 有 agent() 沒寫 model 也沒寫 agentType，"
        "會繼承主模型計價。在 opts 物件寫出 model（或用 agentType 指定有固定模型的 agent）再送；"
        "opts 用變數傳入的呼叫不會被擋，確定要繼承時在該行加 `// workflow-routing-gate-ignore`。"
        + RULE
        + f"來源：{origin}；缺漏行號：{lines}{more}"
        + (
            f"；另有 fable 未附 `<fable-ok: 理由>` 的行：{', '.join(str(n) for n in fable[:10])}"
            if fable
            else ""
        )
    )


def audit(event: dict) -> None:
    path = state_dir() / "model-routing-gate.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            path,
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
    except OSError:
        return
    try:
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
            row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **event}
            os.write(fd, (json.dumps(row, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)


def decide(payload: dict) -> dict | None:
    tool = payload.get("tool_name")
    ti = payload.get("tool_input")
    if not isinstance(ti, dict):
        return None
    if tool in AGENT_TOOLS:
        verdict = agent_decision(ti)
    elif tool == "Workflow":
        verdict = workflow_decision(ti, payload.get("cwd"))
    else:
        return None
    if verdict is None:
        return None
    rule, message = verdict
    audit({"session": payload.get("session_id"), "tool": tool, "rule": rule})
    return deny(message)


def main() -> int:
    if disabled():
        return 0
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0
    try:
        out = decide(payload) if isinstance(payload, dict) else None
    except Exception:  # noqa: BLE001 - 提示型偏嚴：判不出來就放行
        return 0
    if out:
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
