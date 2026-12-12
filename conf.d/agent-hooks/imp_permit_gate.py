"""放寬 imp Contract 要使用者事前簽發的 permit（PreToolUse: Write / Edit / MultiEdit）。

在有 .imp.toml 的 repo 裡，對 docs/contract/<id>.md 或 .imp.toml 的修改先交給 charliie-dev/meta 的
imp:weakens 判斷是否放寬（刪 tests／covers、改 id、加 owner、降 approvals、改 [[tests]]、
加 phase.ignore 等，規則只在 meta）。放寬時要有一張使用者用 imp-permit 簽發、綁定本 session、
repo 與目標檔、30 分鐘內有效、用一次就作廢的 permit，否則 deny 並給出使用者要跑的指令。

0. Threat model：
- 安全型 gate：防 agent 為了讓測試或 Stop gate 過關而放寬 Contract。授權來自 gate 外部、
  由使用者事前簽發的 permit，不從待改內容、commit message 或 prompt 反解。判不出來一律 deny。
- 明文不承諾：
  1. 只看 Write / Edit / MultiEdit；用 Bash（rm、sed -i、git checkout、python）改或刪 Contract 不攔。
  2. permit 是使用者同意這一次放寬，不證明修改內容正確，也不檢查 Contract 內文是否被改弱。
  3. agent 可以向使用者要 permit；給不給是使用者的判斷，gate 只保證沒有 permit 就過不去。
  4. 第一次在 repo 加 .imp.toml 或新 Contract 不算放寬（沒有舊內容可比）。

1. Surface 四分表：
| 類別 | 範圍 |
|---|---|
| Locked | 本檔與 imp-permit（nix store）、meta 的 imp-weakens.py |
| Editable | 讓要求更嚴或不變的 Contract／.imp.toml 修改 |
| Append-only | ~/.local/state/agent-hooks/imp-permit-gate.jsonl（每次 deny 與 permit 使用） |
| Human-controlled | ~/.local/state/agent-hooks/imp-permits/（permit）、imp-permit-gate.disabled、settings.json 註冊；agent-guard 對這些路徑的寫入（含大小寫變體）與提到 imp-permit 的 Bash 指令一律 ask（見繞行第 2 條） |

Locked 面三路徑：
- bootstrap：switch 裝上本檔與 imp-permit 後，由人註冊進 settings.json。
- update：本檔在 home-manager（沒有 Contract 管它），commit + switch；判定規則在 meta，走 meta 的 PR。
- recovery：使用者 `touch ~/.local/state/agent-hooks/imp-permit-gate.disabled`（agent-guard 會 ask），
  或簽一張 permit 放行單次修改，或從 settings.json 移除。

4. 繞行場景表：
1. 用 Bash 刪 tests 或刪 Contract → 不承諾（第 1 條）；下次 imp:check 與 review 看得到。
2. 自己寫 permit 檔或執行 imp-permit → agent-guard 只要 Bash 指令的任一字（含引號字串、heredoc 內文、
   變數指派值、去引號後的拼接字 `"imp-"'permit'`；不含註解）出現 imp-permit／imp_permit／imp-permits
   （不分大小寫，排除 imp-permit-gate），
   或萬用字元可能展開成這些名字（`imp-permi?`），就 ask：涵蓋直接執行、`python3 <路徑>`、變數、xargs、
   複製後執行、`python3 -c`／heredoc 直接寫 permit 檔。Write／Edit 寫進 permits 目錄時路徑比對不分大小寫
   （`Agent-Hooks/IMP-PERMITS` 也 ask）。未涵蓋：名字在指令裡完全不出現的寫法（`$'imp\x2dpermit'`、
   `"$a$b"` 這類執行期組字、先寫腳本到磁碟下一次再執行），屬刻意規避，不承諾。代價：在 home-manager 裡
   跑 imp_permit.py 本身的測試或 commit 訊息提到 imp-permit 也會 ask（gate 本身的 imp_permit_gate* 不會）。
3. 拿別的 session 或別的 Contract 的 permit → permit 綁 session id、repo 真實路徑與目標；不符就不算。
4. 一張 permit 放行多次修改 → 用過即刪除；第二次修改要新的 permit。
5. 把 mise 或 imp:weakens 弄壞 → 判不出來時 deny（安全型），使用者可用 permit 或 sentinel 放行。
6. 把放寬拆成「先改壞 frontmatter 讓舊內容無法解析，再刪 tests」→ 第一步「新內容無法解析」本身就算放寬。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TOOLS = frozenset({"Write", "Edit", "MultiEdit"})
TIMEOUT = 30  # IMP_PERMIT_GATE_TIMEOUT 秒
_CONTRACT_RE = re.compile(r"docs/contract/[^/]+\.md")
_CONTROL_RE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)
PERMIT_CMD = "~/.config/agent-hooks/imp-permit"


def state_dir() -> Path:
    return Path(
        os.environ.get("IMP_PERMIT_STATE_DIR")
        or os.path.expanduser("~/.local/state/agent-hooks")
    )


def clean(text: str, limit: int = 1500) -> str:
    text = _CONTROL_RE.sub("", text)
    return text if len(text) <= limit else text[:limit] + "…"


def permit_key(session: str, root: str, target: str) -> str:
    return hashlib.sha256(f"{session}\0{root}\0{target}".encode()).hexdigest()[:32]


def find_root(path: str) -> Path | None:
    p = Path(os.path.realpath(path))
    home = Path(os.path.realpath(os.path.expanduser("~")))
    for d in p.parents:
        if (d / ".imp.toml").is_file():
            return d
        if (d / ".git").exists() or d == home:
            return None
    return None


def target_of(rel: str) -> str | None:
    if rel == ".imp.toml":
        return rel
    if _CONTRACT_RE.fullmatch(rel) and not rel.endswith("/behaviors.md"):
        return Path(rel).stem
    return None


def proposed(tool: str, ti: dict, path: str) -> str | None:
    """修改後的完整內容；Edit 套不上（old_string 不在檔內）時回 None，交給工具自己報錯。"""
    if tool == "Write":
        content = ti.get("content")
        return content if isinstance(content, str) else None
    try:
        text = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    edits = ti.get("edits") if tool == "MultiEdit" else [ti]
    if not isinstance(edits, list):
        return None
    for e in edits:
        old, new = (e or {}).get("old_string"), (e or {}).get("new_string")
        if not isinstance(old, str) or not isinstance(new, str) or old not in text:
            return None
        text = (
            text.replace(old, new)
            if e.get("replace_all")
            else text.replace(old, new, 1)
        )
    return text


def judge(root: Path, rel: str, content: str) -> tuple[list[str] | None, str]:
    """(reasons, error)：reasons 為 [] 表示沒放寬；None 表示判不出來，error 說明原因。"""
    exe = os.environ.get("IMP_PERMIT_GATE_MISE") or shutil.which("mise")
    if not exe:
        return None, "找不到 mise"
    fd, tmp = tempfile.mkstemp(prefix="imp-weakens.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        try:
            timeout = int(os.environ.get("IMP_PERMIT_GATE_TIMEOUT") or TIMEOUT)
        except ValueError:
            timeout = TIMEOUT
        r = subprocess.run(
            [exe, "run", "-q", "imp:weakens", rel, tmp],
            cwd=root,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        return None, f"imp:weakens 無法執行：{type(e).__name__}"
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
    if r.returncode in (0, 1):
        try:
            data = json.loads(r.stdout)
            reasons = data["weakens"]
            if isinstance(reasons, list) and (reasons != []) == (r.returncode == 1):
                return [str(x) for x in reasons], ""
        except (ValueError, KeyError, TypeError):
            pass
    return None, f"imp:weakens exit {r.returncode}：{clean(r.stderr.strip(), 300)}"


def _open_regular(path: Path, flags: int) -> int:
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        os.close(fd)
        raise OSError(f"not a regular single-link file: {path}")
    return fd


def take_permit(session: str, root: str, target: str) -> dict | None:
    """有效 permit 就刪掉（單次）並回傳；沒有、過期或內容不符回 None。"""
    path = state_dir() / "imp-permits" / f"{permit_key(session, root, target)}.json"
    try:
        fd = _open_regular(path, os.O_RDONLY)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        raw = f.read(4096)
    with contextlib.suppress(OSError):
        os.unlink(path)
    try:
        permit = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(permit, dict):
        return None
    ok = (
        permit.get("session") == session
        and permit.get("root") == root
        and permit.get("target") == target
        and isinstance(permit.get("expires"), (int, float))
        and permit["expires"] > time.time()
    )
    return permit if ok else None


def audit(event: dict) -> None:
    path = state_dir() / "imp-permit-gate.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = _open_regular(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    except OSError as e:
        print(f"imp-permit-gate: cannot write audit log: {e}", file=sys.stderr)
        return
    try:
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **event}
        os.write(fd, (json.dumps(line, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)


def decide(payload: dict) -> dict | None:
    tool = payload.get("tool_name")
    ti = payload.get("tool_input") or {}
    raw = ti.get("file_path") if isinstance(ti, dict) else None
    if tool not in TOOLS or not isinstance(raw, str) or not raw:
        return None
    path = (
        raw
        if os.path.isabs(raw)
        else os.path.join(payload.get("cwd") or os.getcwd(), raw)
    )
    root = find_root(path)
    if root is None:
        return None
    rel = Path(os.path.realpath(path)).relative_to(root).as_posix()
    target = target_of(rel)
    if target is None:
        return None
    content = proposed(tool, ti, path)
    if content is None:
        return None
    reasons, error = judge(root, rel, content)
    if reasons == []:
        return None
    session = str(payload.get("session_id") or "")
    base = {"session": session, "root": str(root), "target": target, "path": rel}
    permit = take_permit(session, str(root), target) if session else None
    if permit is not None:
        audit({"event": "permit-used", **base, "reasons": reasons, "error": error})
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "permissionDecisionReason": "imp-permit-gate：使用者簽發的 permit 已用掉",
                "additionalContext": clean(
                    f"imp-permit-gate：{rel} 的這次放寬由使用者的 permit 放行，permit 已作廢；"
                    "再放寬要新的 permit。"
                ),
            }
        }
    audit({"event": "deny", **base, "reasons": reasons, "error": error})
    why = "\n".join(f"- {r}" for r in reasons) if reasons else f"- 無法判定：{error}"
    cmd = f"! {PERMIT_CMD} --session {shlex.quote(session)} --repo {shlex.quote(str(root))} {shlex.quote(target)}"
    text = (
        f"imp-permit-gate：這次修改會放寬 {rel}，需要使用者簽發的 permit：\n{why}\n"
        "放寬 Contract 要使用者同意。說明為什麼要放寬，請使用者在提示列執行：\n"
        f"{cmd}\n"
        "permit 30 分鐘內有效、只放行一次修改，請把整個修改合成一次 Write 或 Edit。"
        "不需要放寬時，改成不刪 tests、covers 的寫法。"
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": clean(text, 3000),
        }
    }


def main() -> int:
    if (
        os.environ.get("IMP_PERMIT_GATE_DISABLE") == "1"
        or (state_dir() / "imp-permit-gate.disabled").exists()
    ):
        return 0
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    try:
        out = decide(payload)
    except Exception as e:  # noqa: BLE001 - 安全型：範圍內出錯一律 deny
        out = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": clean(
                    f"imp-permit-gate 內部錯誤（{type(e).__name__}: {e}），為安全起見擋下；"
                    "使用者可建立 ~/.local/state/agent-hooks/imp-permit-gate.disabled 暫停本 gate。"
                ),
            }
        }
    if out:
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
