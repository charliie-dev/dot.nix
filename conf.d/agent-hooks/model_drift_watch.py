# Adapted from GGGODLIN/gggodlin-cc-harness hooks/model-drift-watch.sh (MIT, see README.md).
"""新模型 ID 提醒（UserPromptSubmit）。

讀 transcript 尾端最後一筆 assistant 訊息的 message.model（實際回應的模型 ID）。第一次看到某個
ID 時記進 ~/.local/state/agent-hooks/seen-models.txt，並用 systemMessage 告訴使用者：`opus`
這類別名可能已換到新版本，值得重看模型相關的設定與習慣（路由規則、subagent 選模型）。

0. Threat model：提示型，判不出來就靜默。
- 明文不承諾：只看 assistant 訊息的 model 欄位（不會被 Agent 參數或注入文字裡的同名字串誤中，
  因為逐行以 JSON 解析）；transcript 還沒有 assistant 訊息時不提醒；seen 檔被刪會重新提醒一次。

1. Surface：Locked＝本檔（nix store）；Append-only＝seen-models.txt、model-drift-watch.jsonl；
   Human-controlled＝settings.json 註冊、~/.local/state/agent-hooks/model-drift-watch.disabled。
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import time
from pathlib import Path

TAIL_BYTES = 200_000
_MODEL_RE = re.compile(r"[A-Za-z0-9._:@/\[\]-]{1,120}")


def state_dir() -> Path:
    return Path(
        os.environ.get("MODEL_DRIFT_STATE_DIR")
        or os.path.expanduser("~/.local/state/agent-hooks")
    )


def last_model(transcript: str) -> str | None:
    try:
        fd = os.open(transcript, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - TAIL_BYTES))
        lines = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("type") != "assistant":
            continue
        model = (entry.get("message") or {}).get("model")
        if (
            isinstance(model, str)
            and _MODEL_RE.fullmatch(model)
            and model != "<synthetic>"
        ):
            return model
    return None


def append_line(path: Path, text: str) -> None:
    fd = os.open(
        path,
        os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
        0o600,
    )
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise OSError(f"not a regular file: {path}")
        os.write(fd, (text + "\n").encode())
    finally:
        os.close(fd)


def decide(payload: dict) -> dict | None:
    transcript = payload.get("transcript_path")
    if not isinstance(transcript, str) or not transcript:
        return None
    model = last_model(transcript)
    if model is None:
        return None
    d = state_dir()
    d.mkdir(parents=True, exist_ok=True)
    seen_path = d / "seen-models.txt"
    try:
        fd = os.open(seen_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None
            seen = set(f.read().decode("utf-8", "replace").split())
    except FileNotFoundError:
        seen = set()
    if model in seen:
        return None
    append_line(seen_path, model)
    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "session": payload.get("session_id"),
        "model": model,
    }
    append_line(d / "model-drift-watch.jsonl", json.dumps(row, ensure_ascii=False))
    return {
        "systemMessage": (
            "🆕 第一次看到這個模型 ID。若是 opus／sonnet 等別名換到了新版本，"
            "可以重看模型路由規則與 subagent 選模型的習慣。模型："
            f"{model}"
        )
    }


def main() -> int:
    if (state_dir() / "model-drift-watch.disabled").exists():
        return 0
    try:
        payload = json.load(sys.stdin)
        out = decide(payload) if isinstance(payload, dict) else None
    except Exception:  # noqa: BLE001 - 提示型：出錯就靜默
        return 0
    if out:
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
