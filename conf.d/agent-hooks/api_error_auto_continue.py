# Adapted from GGGODLIN/gggodlin-cc-harness hooks/api-error-auto-continue.py (MIT, see README.md).
"""API 錯誤後自動續跑（StopFailure / Stop / SessionEnd / UserPromptSubmit），經 Rex 在原 pane 打字。

用法：api-error-auto-continue failure|stop|end|prompt，stdin 是 hook payload。

- failure（StopFailure）：錯誤可重試（server_error、overloaded、串流中斷、中繼站串流開始後才回的
  暫時性過載、上游 429）時，以
  `rex do agent_auto_continue -b $REX_BLOCK kind=… session=… delay=…` 交給 Rex。送什麼文字、
  等幾秒、連續上限（每個 Claude Code session 分開計）與開關都在 home-manager 的 Rex 設定
  （modules/apps/rex/init.lua）；本檔只判斷錯誤類型，429 時從錯誤訊息的
  「not asked again before HH:MM」算出要等幾秒。
  Rex 回 scheduled、秒數與當下 Claude Code 的 pid 後，本檔寫下 marker（block、一次性 token、pid），
  背景程序（--send）等完、確認 marker 的 token 還是自己那個，才以 pid 呼叫
  agent_auto_continue_send：init.lua 的 action 沒有計時器（rex.after 只在 rex do 腳本裡有）。
  Rex 回 cap_reached 時也寫 marker（不含 token），讓這個 session 下一次正常結束時歸零。
- stop（Stop）／end（SessionEnd）：刪掉本 session 的 marker（取消還在等的送字），並呼叫
  agent_auto_continue_reset 讓 Rex 歸零這個 session 的計數。
- prompt（UserPromptSubmit）：使用者自己送出 prompt（或本 hook 送的續跑文字送達）後，拿掉 marker
  的 token，還在等的送字就取消；marker 留著，讓這一輪的 Stop 照樣歸零。

0. Threat model：提示型自動化，判不出來就什麼都不做（不打字）。
- 送字的三道條件：marker 的 token 相符（沒被 Stop／SessionEnd／UserPromptSubmit 或新的失敗取代）；
  Rex 看到的 Claude Code 根紀錄 pid 等於排程時那個、狀態是 idle／error／done（init.lua 的
  send_states），且沒有同 pid 的紀錄在 working／blocked；pane 的前景程式 pid 也是它。
  所以 Claude Code 已離開、換成 shell 或 Ctrl+G 開的編輯器、換成新的 Claude Code 時都不打字。
- 明文不承諾：只認上面五種錯誤（暫時性過載只認 error=unknown、以 `API Error:` 開頭且含
  OVERLOAD_MARKERS 原句的訊息，泛用的 "Please try again later." 或一般對話裡引用原句都不算）；不保證續跑會成功（同一上限可能再撞，由 Rex 的連續上限止損）；
  使用者正在輸入框打字但還沒送出時可能交錯（Claude Code 這時仍回報 idle）；
  同一個 Claude Code 程序裡 /clear 後的新 session 只靠 SessionEnd 刪 marker，沒註冊 SessionEnd
  時會收到續跑文字；不在 Rex（沒有 REX_BLOCK）或不是互動 session（`claude -p` 等）時不動作。

1. Surface：Locked＝本檔（nix store）、init.lua 的 action（nix store）；
   Append-only＝~/.local/state/agent-hooks/api-error-auto-continue.jsonl；
   Editable（本檔自己寫）＝~/.local/state/agent-hooks/api-error-auto-continue/<session>（marker，
   以暫存檔加 rename 寫入，讀取時不跟隨 symlink）；
   Human-controlled＝settings.json 註冊、~/.local/state/agent-hooks/api-error-auto-continue.disabled、
   init.lua 的 auto_continue.enabled。
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

RETRYABLE_TYPES = {"server_error", "overloaded"}
STREAM_CUT_MARKER = "stream disconnected before completion"
# 串流開始後（例如已有 thinking block）上游才回容量過載時，中繼站已送出 HTTP 200，
# 只能改送 SSE error(type=api_error)，CC 會歸成 error=unknown；只收已實證的暫時性過載原句
OVERLOAD_MARKERS = (
    "This model is currently experiencing high demand. Spikes in demand are usually temporary. Please try again later.",
    "Our servers are currently overloaded. Please try again later.",
)
RATE_LIMIT_MARKER = "API Error: Request rejected (429)"
RATE_LIMIT_BASE = 30
HELD_UNTIL_RE = re.compile(
    r"not asked again before (?:([A-Z][a-z]{2})\s+(\d{1,2})\s+)?(\d{2}):(\d{2})\s+UTC([+-])(\d{1,2})(?::(\d{2}))?"
)
MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        ],
        1,
    )
}
_BLOCK_RE = re.compile(r"block:[0-9a-f-]{36}")
_SESSION_RE = re.compile(r"[^A-Za-z0-9_-]")
REX_APP = (
    "~/Library/Application Support/com.superlogical.rex/RexServer/Versions/Current/"
    "Rex Server.app/Contents/MacOS/rex"
)


def state_dir() -> Path:
    return Path(
        os.environ.get("API_ERROR_AUTO_CONTINUE_STATE_DIR")
        or os.path.expanduser("~/.local/state/agent-hooks")
    )


def classify(payload: dict) -> str | None:
    error = payload.get("error") or ""
    message = payload.get("last_assistant_message") or ""
    if error in RETRYABLE_TYPES:
        return error
    if error == "unknown" and STREAM_CUT_MARKER in message:
        return "stream_cut"
    if (
        error == "unknown"
        and message.startswith("API Error:")
        and any(m in message for m in OVERLOAD_MARKERS)
    ):
        return "transient_overload"
    if error == "rate_limit" and RATE_LIMIT_MARKER in message:
        return "rate_limit"
    return None


def rate_limit_delay(message: str, now: datetime | None = None) -> int:
    m = HELD_UNTIL_RE.search(message or "")
    if not m:
        return RATE_LIMIT_BASE
    mon, day, hh, mm, sign, off_h, off_m = m.groups()
    off = int(off_h) * 60 + int(off_m or 0)
    tz = timezone(timedelta(minutes=off if sign == "+" else -off))
    cur = (now or datetime.now(UTC)).astimezone(tz)
    try:
        target = datetime(
            cur.year,
            MONTHS.get(mon, cur.month) if mon else cur.month,
            int(day) if day else cur.day,
            int(hh),
            int(mm),
            tzinfo=tz,
        )
    except ValueError:
        return RATE_LIMIT_BASE
    if not mon and target < cur - timedelta(hours=12):
        target += timedelta(days=1)
    return max(RATE_LIMIT_BASE, math.ceil((target - cur).total_seconds()) + 2)


def interactive(transcript: str) -> bool:
    """claude -p children inherit REX_BLOCK; only the interactive CLI may type into the pane."""
    try:
        fd = os.open(transcript, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return True  # the first turn's transcript may not exist yet
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return False
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - 65536))
        lines = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("entrypoint"):
            return entry["entrypoint"] == "cli"
    return True


def rex_bin() -> str | None:
    # An override (tests, a stub) is the only candidate: falling back to the real rex would type
    # into a live pane once the override is gone, e.g. after a test removed its temporary directory.
    if "API_ERROR_AUTO_CONTINUE_REX" in os.environ:
        candidates = (os.environ["API_ERROR_AUTO_CONTINUE_REX"],)
    else:
        candidates = (shutil.which("rex"), os.path.expanduser(REX_APP))
    for candidate in candidates:
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    return None


def rex_do(block: str, action: str, *pairs: str) -> dict:
    exe = rex_bin()
    if exe is None:
        return {"rex": "missing"}
    r = subprocess.run(
        [exe, "do", action, "-b", block, "--json", *pairs],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=15,
        check=False,
    )
    try:
        result = json.loads(r.stdout) if r.returncode == 0 else None
    except ValueError:
        result = None
    return (
        result
        if isinstance(result, dict)
        else {"rex": f"exit {r.returncode}", "stderr": r.stderr[-200:]}
    )


def marker(session: str) -> Path:
    return state_dir() / "api-error-auto-continue" / _SESSION_RE.sub("_", session)[:128]


def read_marker(session: str) -> dict | None:
    """The session's marker as {"block", "token"?, "pid"?}; a link or a non-file reads as none."""
    try:
        fd = os.open(marker(session), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        text = f.read(4096).decode("utf-8", "replace").strip()
    try:
        data = json.loads(text)
    except ValueError:
        data = {"block": text}  # written before markers held JSON
    return data if isinstance(data, dict) else None


def write_marker(session: str, data: dict) -> None:
    m = marker(session)
    m.parent.mkdir(parents=True, exist_ok=True)
    tmp = m.with_name(f".{m.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, m)  # replaces a planted link instead of writing through it


def log(row: dict) -> None:
    path = state_dir() / "api-error-auto-continue.jsonl"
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
            row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **row}
            os.write(fd, (json.dumps(row, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)


def on_failure(payload: dict) -> None:
    session = str(payload.get("session_id") or "")
    kind = classify(payload)
    base = {
        "event": "failure",
        "session": session,
        "error": payload.get("error"),
        "kind": kind,
    }
    block = os.environ.get("REX_BLOCK", "")
    if kind is None or not session:
        log({**base, "action": "ignore"})
        return
    if not _BLOCK_RE.fullmatch(block):
        log({**base, "action": "no_rex"})
        return
    if not interactive(str(payload.get("transcript_path") or "")):
        log({**base, "action": "not_interactive"})
        return
    pairs = [f"kind={kind}", f"session={session}"]
    if kind == "rate_limit":
        pairs.append(
            f"delay={rate_limit_delay(payload.get('last_assistant_message') or '')}"
        )
    result = rex_do(block, "agent_auto_continue", *pairs)
    action = result.get("action")
    if action == "cap_reached":
        # Rex counted this session; the marker lets its next normal Stop reset the count.
        write_marker(session, {"block": block})
    elif action == "scheduled":
        pid = result.get("pid")
        if not (isinstance(pid, int) and not isinstance(pid, bool) and pid > 0):
            write_marker(session, {"block": block})
            log({**base, "block": block, **result, "action": "no_owner"})
            return
        token = uuid.uuid4().hex
        write_marker(session, {"block": block, "token": token, "pid": pid})
        delay = result.get("delay")
        delay = delay if isinstance(delay, (int, float)) and 0 <= delay <= 3600 else 3
        # Rex actions in init.lua have no timer, so a detached child waits, then asks Rex to send.
        subprocess.Popen(
            [
                sys.executable,
                "-IS",
                os.path.abspath(__file__),
                "--send",
                block,
                str(delay),
                session,
                token,
                str(pid),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    log({**base, "block": block, **result})


def send_later(block: str, delay: str, session: str, token: str, pid: str) -> None:
    time.sleep(float(delay))
    row = {"event": "send", "session": session, "block": block}
    if (state_dir() / "api-error-auto-continue.disabled").exists():
        log({**row, "action": "disabled"})
        return
    # A Stop, SessionEnd or the user's own prompt during the wait removed or disarmed the marker,
    # and a later failure replaced its token: this send is no longer wanted.
    m = read_marker(session)
    if not m or m.get("token") != token or m.get("block") != block:
        log({**row, "action": "cancelled"})
        return
    log({**row, **rex_do(block, "agent_auto_continue_send", f"pid={pid}")})


def on_stop(payload: dict) -> None:
    """Stop and SessionEnd: the turn or session ended, so reset its count and drop the marker."""
    session = str(payload.get("session_id") or "")
    if not session:
        return
    m = read_marker(session)
    if m is None:
        return
    marker(session).unlink(missing_ok=True)
    block = str(m.get("block") or "")
    if _BLOCK_RE.fullmatch(block):
        log(
            {
                "event": "reset",
                "session": session,
                "block": block,
                **rex_do(block, "agent_auto_continue_reset", f"session={session}"),
            }
        )


def on_prompt(payload: dict) -> None:
    """UserPromptSubmit: a prompt reached the session, so a send still waiting is not wanted.

    The marker stays (without its token) so the turn's Stop still resets the count; deleting it
    here would also drop the reset after the continue text this hook typed itself.
    """
    session = str(payload.get("session_id") or "")
    if not session:
        return
    m = read_marker(session)
    if m is None or "token" not in m:
        return
    write_marker(session, {k: v for k, v in m.items() if k != "token"})
    log({"event": "prompt", "session": session, "action": "disarmed"})


def main(argv: list[str]) -> int:
    if (state_dir() / "api-error-auto-continue.disabled").exists():
        return 0
    if (
        argv[1:2] == ["--send"]
        and len(argv) == 7
        and _BLOCK_RE.fullmatch(argv[2])
        and argv[6].isdigit()
    ):
        try:
            send_later(*argv[2:7])
        except Exception as e:  # noqa: BLE001 - 背景程序：出錯只記錄
            log({"event": "internal_error", "error": repr(e)[:300]})
        return 0
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            return 0
        if argv[1:] in (["stop"], ["end"]):
            on_stop(payload)
        elif argv[1:] == ["prompt"]:
            on_prompt(payload)
        elif argv[1:] == ["failure"]:
            on_failure(payload)
    except Exception as e:  # noqa: BLE001 - 提示型：自己出錯就不打字，也不擋 session
        log({"event": "internal_error", "error": repr(e)[:300]})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
