"""Synthetic process-group tests for the shared bounded capture helper."""

import json
import os
import runpy
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "conf.d/bedrock-api-key"
CONTROL = runpy.run_path(str(SCRIPTS / "process_control.py"))
PYTHON = str(Path(sys.executable).resolve())
FAKE_KEY = "synthetic-bearer-held-by-grandchild"


def gone(pid: int) -> bool:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


class ProcessContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = {"HOME": str(self.root), "PATH": "/usr/bin:/bin"}
        self.ready = self.root / "ready.json"
        self.leader = self.root / "leader.py"
        # The leader ignores SIGTERM and its child holds a fake bearer, like
        # doppler-run's emitter or a client tool would.
        self.leader.write_text(
            f"#!{PYTHON}\nimport json,os,signal,subprocess\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            f"child=subprocess.Popen([{PYTHON!r},'-I','-c','import time;time.sleep(60)'],"
            f"env={{'AWS_BEARER_TOKEN_BEDROCK':{FAKE_KEY!r}}},stdout=subprocess.DEVNULL)\n"
            f"open({str(self.ready)!r},'w').write(json.dumps([os.getpid(),child.pid]))\n"
            "signal.pause()\n"
        )
        self.leader.chmod(0o700)

    def run_capture(self, code: str, **options):
        options.setdefault("timeout", 5)
        options.setdefault("limit", 1024)
        command = [PYTHON, "-I", "-c", code]
        return CONTROL["capture"](command, self.env, **options)

    def test_timeout_kills_the_whole_group_including_grandchild(self):
        with self.assertRaisesRegex(ValueError, "^timeout$"):
            CONTROL["capture"]([str(self.leader)], self.env, timeout=1, limit=1024)
        self.assertTrue(all(gone(pid) for pid in json.loads(self.ready.read_text())))

    def test_exit_status_and_both_streams_reach_the_observer(self):
        seen: list[str] = []
        code = "import sys;print('o');print('e',file=sys.stderr);sys.exit(7)"
        with self.assertRaises(ValueError) as raised:
            self.run_capture(code, observe=lambda name, _data: seen.append(name))
        self.assertEqual(
            (str(raised.exception), raised.exception.returncode), ("failed", 7)
        )
        self.assertEqual(sorted(seen), ["stderr", "stdout"])

    def test_limits_stderr_rejection_start_failure_and_success(self):
        for stream in ("stdout", "stderr"):
            with self.assertRaisesRegex(ValueError, "^output-limit$"):
                self.run_capture(f"import sys;sys.{stream}.write('x'*4096)")
        with self.assertRaisesRegex(ValueError, "^output$"):
            self.run_capture("import sys;sys.stderr.write('e')", reject_stderr=True)
        with self.assertRaisesRegex(ValueError, "^start-or-io$"):
            CONTROL["capture"](
                [str(self.root / "absent")], self.env, timeout=1, limit=1
            )
        self.assertEqual(self.run_capture("print('ok',end='')", cwd=self.root), b"ok")

    def test_signal_handlers_are_restored(self):
        before = {number: signal.getsignal(number) for number in CONTROL["SIGNALS"]}
        self.run_capture("pass")
        self.assertEqual(
            before, {number: signal.getsignal(number) for number in before}
        )

    def test_cancelling_grok_and_verify_callers_kills_the_group(self):
        runtime = self.root / "runtime.json"
        runtime.write_text(json.dumps({
            "doppler_run": str(self.leader), "python": PYTHON, "home": str(self.root),
            "helper_path": "/usr/bin:/bin", "process_control": str(SCRIPTS / "process_control.py"),
        }))  # fmt: skip
        verify = (
            f"import runpy,sys\nfrom pathlib import Path\nv=runpy.run_path({str(SCRIPTS / 'verify.py')!r})\n"
            f"try: v['capture']([{str(self.leader)!r}],{self.env!r},Path({str(self.root)!r}),{str(SCRIPTS / 'process_control.py')!r})\n"
            "except KeyboardInterrupt: sys.exit(130)\n"
        )
        callers = {
            "grok": [PYTHON, "-I", str(SCRIPTS / "grok.py"), str(runtime), "key"],
            "verify": [PYTHON, "-I", "-c", verify],
        }
        for (name, command), number in zip(
            callers.items(), (signal.SIGTERM, signal.SIGHUP)
        ):
            with self.subTest(caller=name):
                self.ready.unlink(missing_ok=True)
                process = subprocess.Popen(
                    command,
                    env=self.env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                deadline = time.monotonic() + 8
                while not self.ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                pids = json.loads(self.ready.read_text())
                process.send_signal(number)
                stdout, _stderr = process.communicate(timeout=8)
                self.assertEqual((process.returncode, stdout), (130, b""))
                self.assertTrue(all(gone(pid) for pid in pids))


if __name__ == "__main__":
    unittest.main(verbosity=2)
