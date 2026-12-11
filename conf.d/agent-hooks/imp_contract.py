"""imp Contract 提醒、待驗清單與 Stop 收據關卡（PreToolUse / PostToolUse / Stop）。

用法：imp-contract preflight|pending|stop，stdin 是 hook payload。只在路徑往上找得到
.imp.toml 的 repo 生效；Contract 怎麼解析、哪些檔受管、收據是否有效，全由 charliie-dev/meta
的 imp:covers、imp:check、imp:verify 判定（經 repo 的 mise task include 呼叫），本檔不重做。

- preflight（PreToolUse Write/Edit/MultiEdit/NotebookEdit）：改到某份 Contract `covers` 的檔，
  每個 session 每份 Contract 注入一次提醒（id、標題、tests、要跑的指令）。不擋。
- pending（PostToolUse 同上）：把該 Contract 記入本 session 待驗清單。改的是
  docs/contract/*.md 或 .imp.toml 時當場跑 imp:check，失敗就以 decision=block 把錯誤回給 agent。
  Contract 通過 imp:check 且 frontmatter 跟本 session 上次不同時，再跑 imp:blast（sem 找 covers
  以外的呼叫端），有結果就以 additionalContext 提示；只提示，出錯只記稽核。
  同一時點，每個 session 每份 Contract 提示一次用 contract-review skill 審內容。
- stop（Stop）：待驗清單裡有 tests 的 Contract 都要有 imp:verify 認可的收據（最後一次
  imp:run 全過，且 tests、執行指令、被涵蓋檔與測試檔內容都沒變），否則 block 並列出指令。

0. Threat model：
- 防漂移：誠實但健忘的 agent 改了受 Contract 管的程式卻沒跑它的測試就收工。
- 明文不承諾：
  1. 只看 Write/Edit/MultiEdit/NotebookEdit；用 Bash（sed -i、python、git checkout）改檔不會進待驗清單。
  2. 收據放在 repo 外的使用者快取（~/.cache/imp/receipts），agent 能直接寫一筆假的；收據是
     「跑過」的紀錄，不是證明。要人在場的關卡是之後的 permit。
  3. 型別是「提示型偏安全」：Stop 有自動放行（缺收據集合連續 3 次不變，或本 session 累計 block 6 次），
     且 mise 或 imp 本身出錯一律放行，只留 systemMessage 與稽核紀錄。連停數次就能繞過。
  4. Contract 的 `tests: []` 只提醒不要求收據；Contract 內容寫得對不對不在這裡判。
  5. imp:blast 是靜態分析的參考：sem 解不開的動態呼叫、dot 目錄裡的檔都不在清單內，
     沒列出的呼叫端不代表不存在。

1. Surface 四分表：
| 類別 | 範圍 |
|---|---|
| Locked | 本檔（nix store）、meta 的 imp-check.py / imp-receipt.py（repo 不留副本） |
| Editable | repo 內的程式、docs/contract/*.md、.imp.toml（改後當場 imp:check） |
| Append-only | ~/.local/state/agent-hooks/imp-contract.jsonl（Stop 放行、錯誤與 imp:blast 失敗的稽核） |
| Human-controlled | settings.json 註冊、~/.local/state/agent-hooks/imp-contract.disabled、env IMP_CONTRACT_DISABLE=1；只關 imp:blast：imp-blast.disabled、env IMP_BLAST_DISABLE=1；只關 contract-review 提示：imp-review-nudge.disabled、env IMP_REVIEW_NUDGE_DISABLE=1 |

Locked 面三路徑：
- bootstrap：home-manager switch 裝上本檔，再由人註冊進 settings.json；meta 的 atom 經 mise include
  取得，repo 沒有 include 時 mise 找不到 task，本檔一律放行。
- update：本檔改在 home-manager 走 commit + switch；meta 改動走 meta 的 PR，repo 以 ?ref=main 取用。
- recovery：建立 sentinel（agent-guard 對該目錄寫入一律 ask）或設 env，三個模式都立即放行；
  或從 settings.json 移除。

4. 繞行場景表：
1. 用 Bash 改受管檔 → 不承諾（第 1 條）；下次用 Edit 改到同一 Contract 的檔仍會進清單。
2. 改了測試或 run 範本讓測試變空 → imp:verify 比對 tests 與指令，收據作廢；Contract 改 tests 本身
   會被 pending 當成「改到 Contract 檔」記入清單，也要重跑。
3. 跑完測試再改程式 → 收據記的是跑之前的內容 sha256，imp:verify 判定 stale。
4. 直接寫假收據 → 不承諾（第 2 條）。
5. 連續 Stop 不跑測試 → 第 3 次相同缺漏或第 6 次 block 放行，寫稽核紀錄（第 3 條）。
6. 把 mise 弄壞或讓 imp:verify 逾時 → 放行並寫稽核紀錄（第 3 條；提示型）。
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

EDIT_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
SAME_LIMIT = 3  # IMP_CONTRACT_SAME_LIMIT：同一組缺漏連續出現幾次就放行
TOTAL_LIMIT = 6  # IMP_CONTRACT_TOTAL_LIMIT：一個 session 累計 block 幾次就放行
TIMEOUT = 20  # IMP_CONTRACT_TIMEOUT：covers / check 的秒數；verify 給三倍
BLAST_BUDGET = 15  # IMP_BLAST_BUDGET：imp:blast 掃描的秒數上限（mise 呼叫再多給 15 秒）
_SESSION_RE = re.compile(r"[^A-Za-z0-9_-]")
_COVERS_RE = re.compile(r"^covers:", re.MULTILINE)
_CONTROL_RE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)


def _int_env(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return v if v > 0 else default


def state_dir() -> Path:
    return Path(
        os.environ.get("IMP_CONTRACT_STATE_DIR")
        or os.path.expanduser("~/.local/state/agent-hooks")
    )


def disabled() -> bool:
    return (
        os.environ.get("IMP_CONTRACT_DISABLE") == "1"
        or (state_dir() / "imp-contract.disabled").exists()
    )


def clean(text: str, limit: int = 2000) -> str:
    """去掉控制字元與雙向文字，並截斷：Contract 標題、imp 錯誤訊息都會被塞進給 agent 的訊息。"""
    text = _CONTROL_RE.sub("", text)
    return text if len(text) <= limit else text[:limit] + "…"


def find_root(path: str) -> Path | None:
    """往上找 .imp.toml；先碰到 .git（repo 邊界）或 HOME 就停。"""
    p = Path(os.path.realpath(path))
    home = Path(os.path.realpath(os.path.expanduser("~")))
    for d in [p, *p.parents] if p.is_dir() else p.parents:
        if (d / ".imp.toml").is_file():
            return d
        if (d / ".git").exists() or d == home:
            return None
    return None


def has_covers(root: Path) -> bool:
    for f in (root / "docs" / "contract").glob("*.md"):
        with contextlib.suppress(OSError):
            if _COVERS_RE.search(f.read_text(encoding="utf-8", errors="replace")):
                return True
    return False


def mise(
    root: Path, task: str, *args: str, timeout: int
) -> subprocess.CompletedProcess:
    exe = os.environ.get("IMP_CONTRACT_MISE") or shutil.which("mise")
    if not exe:
        raise RuntimeError("mise not found on PATH")
    return subprocess.run(
        [exe, "run", "-q", task, *args],
        cwd=root,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
        check=False,
    )


# ---- session state -------------------------------------------------------------------------


def _state_path(session: str) -> Path:
    return (
        state_dir()
        / "imp-contract"
        / f"{_SESSION_RE.sub('_', session)[:128] or 'unknown'}.json"
    )


def _read_regular(path: Path) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise OSError(f"not a regular file: {path}")
        return f.read().decode("utf-8", "replace")


@contextlib.contextmanager
def session_state(session: str):
    """鎖住並讀寫本 session 的狀態；平行的 Edit hook 不會互相蓋掉。"""
    path = _state_path(session)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_fd = os.open(
        path.with_suffix(".lock"),
        os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
        0o600,
    )
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        raw = _read_regular(path)
        try:
            state = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            state = {}
        if not isinstance(state, dict):
            state = {}
        for key, empty in (
            ("reminded", []),
            ("pending", {}),
            ("covers", {}),
            ("stop", {}),
            ("blast", {}),
            ("review_nudged", []),
        ):
            if not isinstance(state.get(key), type(empty)):
                state[key] = empty
        yield state
        # 寫暫存檔再 rename：rename 取代的是目錄項本身，路徑被換成 symlink 也不會寫到別處。
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".imp-contract.")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        os.close(lock_fd)


def audit(event: dict) -> None:
    path = state_dir() / "imp-contract.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(
            path,
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
    except OSError as e:
        print(f"imp-contract: cannot write audit log: {e}", file=sys.stderr)
        return
    try:
        st = os.fstat(fd)
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
            event = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **event}
            os.write(fd, (json.dumps(event, ensure_ascii=False) + "\n").encode())
        else:
            print(
                f"imp-contract: audit log is not a regular file: {path}",
                file=sys.stderr,
            )
    finally:
        os.close(fd)


# ---- modes ---------------------------------------------------------------------------------


def _edited_path(payload: dict) -> str | None:
    if payload.get("tool_name") not in EDIT_TOOLS:
        return None
    ti = payload.get("tool_input") or {}
    p = ti.get("file_path") or ti.get("notebook_path")
    if not isinstance(p, str) or not p:
        return None
    return p if os.path.isabs(p) else os.path.join(payload.get("cwd") or os.getcwd(), p)


def _covering(root: Path, path: str) -> list[dict] | None:
    # None：repo 沒有任何 covers（不必呼叫 mise）或 mise 失敗，都不留快取。
    if not has_covers(root):
        return None
    r = mise(
        root, "imp:covers", path, timeout=_int_env("IMP_CONTRACT_TIMEOUT", TIMEOUT)
    )
    if r.returncode != 0:
        return None
    data = json.loads(r.stdout)
    return [c for c in data if isinstance(c, dict) and isinstance(c.get("id"), str)]


def preflight(payload: dict, session: str) -> dict | None:
    path = _edited_path(payload)
    root = find_root(path) if path else None
    if root is None:
        return None
    contracts = _covering(root, path)
    if contracts is None:
        return None
    with session_state(session) as st:
        # 空結果也快取，PostToolUse 就不必再問一次 mise。
        st["covers"][os.path.realpath(path)] = {
            "root": str(root),
            "contracts": contracts,
        }
        fresh = [c for c in contracts if f"{root}\t{c['id']}" not in st["reminded"]]
        st["reminded"] += [f"{root}\t{c['id']}" for c in fresh]
    if not fresh:
        return None
    lines = []
    for c in fresh:
        tests = ", ".join(map(str, c.get("tests") or []))
        tail = (
            f"tests：{tests} → 收工前在 repo 根目錄跑 `mise run imp:run {c['id']}`"
            if tests
            else "沒有 tests，只靠 review 守住"
        )
        lines.append(
            f"- `{c['id']}`（{c.get('path', '')}）：{c.get('title', '')}；{tail}"
        )
    text = (
        "imp-contract：這次要改的檔受下列 Contract 管。改動不能違反 Contract；若要改 Contract 本身，"
        "先跟使用者確認。\n" + "\n".join(lines) + f"\nrepo：{root}"
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "additionalContext": clean(text),
        }
    }


def _is_contract_file(root: Path, path: str) -> bool:
    rel = Path(os.path.realpath(path)).relative_to(root).as_posix()
    return rel == ".imp.toml" or (
        re.fullmatch(r"docs/contract/[^/]+\.md", rel) is not None
    )


def _blast_disabled() -> bool:
    return (
        os.environ.get("IMP_BLAST_DISABLE") == "1"
        or (state_dir() / "imp-blast.disabled").exists()
    )


def _frontmatter_digest(path: str) -> str | None:
    try:
        text = _read_regular(Path(path))
    except OSError:
        return None
    if not text or not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    head = text[: end if end != -1 else len(text)]
    return hashlib.sha256(head.encode("utf-8")).hexdigest()


def _fmt_dep(d: dict) -> str:
    line = d.get("line")
    where = f"{d.get('file')}:{line}" if line else str(d.get("file"))
    return f"{d.get('name')}（{where}）"


def blast_note(root: Path, path: str, session: str) -> str | None:
    """Contract 寫入且 imp:check 通過後：以 imp:blast 列出 covers 以外的呼叫端。

    每份 Contract 的 frontmatter 沒變就不重跑；出錯只記稽核，不提示。"""
    rel = Path(os.path.realpath(path)).relative_to(root).as_posix()
    if (
        _blast_disabled()
        or re.fullmatch(r"docs/contract/[^/]+\.md", rel) is None
        or rel.endswith("/behaviors.md")
    ):
        return None
    digest = _frontmatter_digest(path)
    if digest is None:
        return None
    key = f"{root}\t{rel}"
    with session_state(session) as st:
        if st["blast"].get(key) == digest:
            return None
        st["blast"][key] = digest
    budget = _int_env("IMP_BLAST_BUDGET", BLAST_BUDGET)
    os.environ["IMP_BLAST_BUDGET"] = str(budget)
    try:
        r = mise(root, "imp:blast", rel, timeout=budget + 15)
        data = json.loads(r.stdout) if r.returncode == 0 else None
    except (subprocess.TimeoutExpired, ValueError, RuntimeError, OSError) as e:
        audit(
            {
                "event": "blast_error",
                "repo": str(root),
                "path": rel,
                "error": repr(e)[:300],
            }
        )
        return None
    if not isinstance(data, dict):
        audit(
            {
                "event": "blast_error",
                "repo": str(root),
                "path": rel,
                "error": f"exit {r.returncode}: {clean((r.stderr or '').strip(), 300)}",
            }
        )
        return None
    outside = [o for o in data.get("outside") or [] if isinstance(o, dict)]
    unseen = [str(u) for u in data.get("unseen") or []]
    if not outside and not unseen:
        return None
    lines = [
        (
            f"imp-contract：`{data.get('contract')}` 的 covers 涵蓋 {data.get('covered')} 個檔。"
            "sem 找到下列 entity 在 covers 以外有呼叫端；動工前確認這些呼叫端會不會受影響，"
            "或該不該納進 covers："
        )
    ]
    for o in outside:
        deps = [d for d in o.get("dependents") or [] if isinstance(d, dict)]
        shown = "、".join(_fmt_dep(d) for d in deps[:5])
        more = f" 等 {len(deps)} 處" if len(deps) > 5 else ""
        lines.append(f"- `{o.get('entity')}`（{o.get('file')}）← {shown}{more}")
    if not outside:
        lines.append("- 能分析的檔都沒有 covers 以外的呼叫端。")
    if unseen:
        lines.append(
            "sem 不分析 dot 目錄，這些檔的呼叫端沒查：" + "、".join(unseen[:10])
        )
    if data.get("incomplete"):
        lines.append(
            f"有 {data['incomplete']} 個 entity 的呼叫端 sem 沒能全部解析（別名、動態呼叫），"
            "清單可能不完整。"
        )
    if data.get("truncated"):
        lines.append("掃描到上限就停了，只列出前面的檔與 entity。")
    return "\n".join(lines)


def review_nudge(root: Path, path: str, session: str) -> str | None:
    """Contract 通過 imp:check 後，每個 session 每份 Contract 提示一次 contract-review。"""
    rel = Path(os.path.realpath(path)).relative_to(root).as_posix()
    if (
        os.environ.get("IMP_REVIEW_NUDGE_DISABLE") == "1"
        or (state_dir() / "imp-review-nudge.disabled").exists()
        or re.fullmatch(r"docs/contract/[^/]+\.md", rel) is None
        or rel.endswith("/behaviors.md")
    ):
        return None
    key = f"{root}\t{rel}"
    with session_state(session) as st:
        if key in st["review_nudged"]:
            return None
        st["review_nudged"].append(key)
    return (
        f"imp-contract：{rel} 通過了 imp:check（只驗格式）。在請人 approve 或開工前，"
        "用 contract-review skill 審它的內容：義務可不可測、tests 守不守得住、covers 大小、"
        "有沒有需求沒要的東西。使用者說不用就跳過。"
    )


def pending(payload: dict, session: str) -> dict | None:
    path = _edited_path(payload)
    root = find_root(path) if path else None
    if root is None:
        return None
    with session_state(session) as st:
        cached = st["covers"].pop(os.path.realpath(path), None)
    contracts = (
        cached["contracts"]
        if cached and cached.get("root") == str(root)
        else _covering(root, path)
    )
    ids = [c["id"] for c in contracts or [] if c.get("tests")]
    if ids:
        with session_state(session) as st:
            have = st["pending"].setdefault(str(root), [])
            have += [i for i in ids if i not in have]
    if not _is_contract_file(root, path):
        return None
    r = mise(root, "imp:check", timeout=_int_env("IMP_CONTRACT_TIMEOUT", TIMEOUT))
    if r.returncode == 0:
        notes = [
            n
            for n in (
                blast_note(root, path, session),
                review_nudge(root, path, session),
            )
            if n
        ]
        if not notes:
            return None
        return {
            "hookSpecificOutput": {
                "hookEventName": "PostToolUse",
                "additionalContext": clean("\n\n".join(notes), 3500),
            }
        }
    reason = (
        f"imp-contract：imp:check 失敗（exit {r.returncode}），修好 Contract 或 .imp.toml 再繼續：\n"
        + clean((r.stderr or r.stdout).strip())
    )
    return {"decision": "block", "reason": reason}


def stop(payload: dict, session: str) -> dict | None:
    with session_state(session) as st:
        todo = {root: list(ids) for root, ids in st["pending"].items() if ids}
    if not todo:
        return None
    missing, errors = [], []
    for root, ids in sorted(todo.items()):
        try:
            r = mise(
                Path(root),
                "imp:verify",
                *ids,
                timeout=3 * _int_env("IMP_CONTRACT_TIMEOUT", TIMEOUT),
            )
            data = json.loads(r.stdout) if r.returncode in (0, 1) else None
            if not isinstance(data, dict) or not isinstance(data.get("missing"), list):
                raise TypeError(
                    f"imp:verify exit {r.returncode}: {clean(r.stderr.strip(), 300)}"
                )
            missing += [
                {**m, "root": root}
                for m in data["missing"]
                if isinstance(m, dict) and "id" in m
            ]
        except (
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
            subprocess.TimeoutExpired,
        ) as e:
            errors.append(f"{root}: {e}")
    same_limit = _int_env("IMP_CONTRACT_SAME_LIMIT", SAME_LIMIT)
    total_limit = _int_env("IMP_CONTRACT_TOTAL_LIMIT", TOTAL_LIMIT)
    with session_state(session) as st:
        if errors:
            # 提示型偏安全：判不出來就放行，留下紀錄。
            audit({"event": "error-release", "session": session, "errors": errors})
            st["pending"], st["stop"] = {}, {}
            return {
                "systemMessage": clean(
                    "imp-contract：無法確認測試收據，已放行：" + "；".join(errors), 600
                )
            }
        if not missing:
            st["pending"], st["stop"] = {}, {}
            return None
        fp = hashlib.sha256(
            "\n".join(sorted(f"{m['root']}\t{m['id']}" for m in missing)).encode()
        ).hexdigest()
        prev = st["stop"]
        same = prev.get("same", 0) + 1 if prev.get("fp") == fp else 1
        total = prev.get("total", 0) + 1
        ids = [f"{m['root']}:{m['id']}" for m in missing]
        if same >= same_limit or total >= total_limit:
            audit(
                {
                    "event": "loop-release",
                    "session": session,
                    "same": same,
                    "total": total,
                    "missing": ids,
                }
            )
            st["pending"], st["stop"] = {}, {}
            return {
                "systemMessage": clean(
                    "imp-contract：連續 Stop 仍缺測試收據，已放行並記錄："
                    + ", ".join(ids),
                    600,
                )
            }
        st["stop"] = {"fp": fp, "same": same, "total": total}
    lines = [
        f"- `{m['id']}`（{m.get('reason', '')}）→ 在 {m['root']} 執行 `{m.get('command', '')}`"
        for m in missing
    ]
    reason = (
        "imp-contract：這個 session 改過受 Contract 管的檔案，下列 Contract 還沒有有效的測試收據：\n"
        + "\n".join(lines)
        + "\n跑到全過再結束；失敗就修好再跑。確定無法執行（例如需要使用者登入或網路）時，"
        "向使用者說明原因後結束。" + f"\n（第 {total} 次，同一組缺漏第 {same} 次）"
    )
    return {"decision": "block", "reason": clean(reason, 4000)}


MODES = {"preflight": preflight, "pending": pending, "stop": stop}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in MODES:
        print("usage: imp-contract preflight|pending|stop", file=sys.stderr)
        return 0
    if disabled():
        return 0
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
        session = str(payload.get("session_id") or "unknown")
        out = MODES[argv[1]](payload, session)
    except Exception as e:  # noqa: BLE001 - 提示型 hook：任何內部錯誤都放行，只留紀錄
        print(f"imp-contract {argv[1]}: {type(e).__name__}: {e}", file=sys.stderr)
        if argv[1] == "stop":
            audit({"event": "crash-release", "error": f"{type(e).__name__}: {e}"})
        return 0
    if out:
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
