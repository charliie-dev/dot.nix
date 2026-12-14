"""Bounded capture of a child run in its own session, killed as a process group."""

import os
import signal
import subprocess
from collections.abc import Callable
from pathlib import Path

SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class ProcessError(ValueError):
    def __init__(self, code: str, returncode: int | None = None) -> None:
        super().__init__(code)
        self.returncode = returncode


def interrupted(_number: int, _frame: object) -> None:
    raise KeyboardInterrupt


def capture(
    command: list[str],
    environment: dict[str, str],
    *,
    timeout: float,
    limit: int,
    cwd: Path | None = None,
    reject_stderr: bool = False,
    observe: Callable[[str, bytes], None] | None = None,
) -> bytes:
    previous = {number: signal.signal(number, interrupted) for number in SIGNALS}
    process, timed_out, output = None, False, (b"", b"")
    try:
        process = subprocess.Popen(
            command, env=environment, cwd=cwd, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
        )  # fmt: skip
        try:
            process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
    except OSError:
        raise ProcessError("start-or-io") from None
    finally:
        for number in SIGNALS:
            signal.signal(number, signal.SIG_IGN)
        try:
            if process is not None:
                # Kill the whole group: a grandchild (the doppler-run child, a
                # client tool) may still hold the bearer after the leader exits.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except OSError:
                    pass  # group already empty
                try:
                    output = process.communicate(timeout=2)
                except subprocess.TimeoutExpired:  # a setsid escapee holds the pipes
                    for stream in (process.stdout, process.stderr):
                        stream.close()
                    process.wait(timeout=2)
                    raise ProcessError("cleanup-failed") from None
        finally:
            for number, handler in previous.items():
                signal.signal(number, handler)
    stdout, stderr = (data or b"" for data in output)
    for name, data in (("stdout", stdout), ("stderr", stderr)):
        if data and observe is not None:
            observe(name, data)
    if timed_out:
        raise ProcessError("timeout")
    if len(stdout) > limit or len(stderr) > limit:
        raise ProcessError("output-limit")
    if process.returncode:
        raise ProcessError("failed", returncode=process.returncode)
    if reject_stderr and stderr:
        raise ProcessError("output")
    return stdout
