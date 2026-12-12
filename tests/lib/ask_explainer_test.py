"""Fixtures for conf.d/agent-hooks/ask_explainer.py, run by tests/apps/ask-explainer.bats.

claude is a stub (ASK_EXPLAINER_CLAUDE) that records its argv and answers with a fixed reading. Covers what
was ported from GGGODLIN/gggodlin-cc-harness at bdd1135: the reader prompt that separates a host only named
in a command from one it connects to, and the light pass-through path (no JSON or regex modules loaded
when the wrapped hook prints no JSON object).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Running the wrapper must not leave __pycache__ beside it in conf.d/.
sys.dont_write_bytecode = True

WRAPPER = (
    Path(__file__).resolve().parents[2] / "conf.d" / "agent-hooks" / "ask_explainer.py"
)
READING = {
    "does": "列出檔案",
    "touches": "目前目錄",
    "reversible": "唯讀，無需復原",
    "mismatch": "無",
    "risk": "低",
}
FAKE_CLAUDE = r"""#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_SEEN"], "w") as f:
    json.dump({"argv": sys.argv[1:], "stdin": sys.stdin.read()}, f)
print(json.dumps({"is_error": False, "result": os.environ["FAKE_TEXT"]}))
"""
HEAVY = ("re", "json", "tempfile", "pathlib", "datetime")


class Wrapper(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        fake = self.tmp / "claude"
        fake.write_text(FAKE_CLAUDE)
        fake.chmod(0o755)
        self.seen = self.tmp / "seen.json"
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.tmp),
            # The reader runs claude in a temporary directory.
            "TMPDIR": str(self.tmp),
            "ASK_EXPLAINER_CLAUDE": str(fake),
            "ASK_EXPLAINER_STATE_DIR": str(self.tmp / "state"),
            "FAKE_SEEN": str(self.seen),
            "FAKE_TEXT": json.dumps(READING, ensure_ascii=False),
        }

    def gate(self, body):
        path = self.tmp / f"gate{len(list(self.tmp.glob('gate*')))}.py"
        path.write_text(f"import sys\nsys.stdin.read()\n{body}\n")
        return [sys.executable, "-IS", str(path)]

    def run_wrapper(self, wrapped, *flags, payload=None):
        payload = payload or {
            "tool_name": "Bash",
            "tool_input": {"command": "ls"},
            "cwd": str(self.tmp),
        }
        return subprocess.run(
            [sys.executable, "-IS", *flags, str(WRAPPER), *wrapped],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            env=self.env,
            timeout=20,
            check=False,
        )

    def test_ask_gets_a_reading_appended(self):
        ask = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": "[fixture-gate] check this",
            }
        }
        done = self.run_wrapper(self.gate(f"print({json.dumps(ask)!r})"))
        reason = json.loads(done.stdout)["hookSpecificOutput"][
            "permissionDecisionReason"
        ]
        self.assertTrue(reason.startswith("[fixture-gate] check this\n\n"))
        self.assertIn("【第三方判讀・haiku】風險：低", reason)

    def test_reader_prompt_separates_named_from_used(self):
        ask = {"hookSpecificOutput": {"permissionDecision": "ask"}}
        self.run_wrapper(self.gate(f"print({json.dumps(ask)!r})"))
        argv = json.loads(self.seen.read_text())["argv"]
        system = argv[argv.index("--system-prompt") + 1]
        self.assertIn("只出現在搜尋字串、比對條件、註解或文字裡", system)
        self.assertIn("只是提到 X，不會連線／寫入", system)

    def test_non_json_output_passes_through_unchanged(self):
        for body, expected in (
            ("", ""),
            ("print('plain text')", "plain text\n"),
            ("print('[1, 2]')", "[1, 2]\n"),
        ):
            with self.subTest(body=body):
                done = self.run_wrapper(self.gate(body))
                self.assertEqual((done.returncode, done.stdout), (0, expected))
        self.assertFalse(self.seen.exists())

    def test_pass_through_loads_no_parsing_modules(self):
        done = self.run_wrapper(self.gate(""), "-X", "importtime")
        loaded = {
            line.rsplit("|", 1)[-1].strip()
            for line in done.stderr.splitlines()
            if line.startswith("import time:")
        }
        self.assertEqual(sorted(loaded & set(HEAVY)), [])

    def test_secrets_stay_out_of_the_prompt_and_the_log(self):
        ask = {"hookSpecificOutput": {"permissionDecision": "ask"}}
        gate = self.gate(f"print({json.dumps(ask)!r})")
        # Fake values, assembled at runtime so secret scanners do not flag this file.
        pw, key, tok, sec, word = (
            "hunter-" + "two",
            "k3y-" + "value",
            "nested-" + "tok",
            "s3cr3t-" + "pw",
            "pa55-" + "word",
        )
        basic = "aHVudGVy" + "LXR3bw=="
        alice, bob = "alice" + ":" + word, "bob" + ":" + word
        secrets = (pw, key, tok, sec, word)
        payloads = (
            {
                "tool_name": "mcp__db__run_query",
                "tool_input": {
                    "query": "select 1",
                    "password": pw,
                    "connection": {
                        "api_key": key,
                        "opts": [{"token": tok}],
                    },
                    "body": json.dumps({"client_secret": sec}),
                },
            },
            {
                "tool_name": "Bash",
                "tool_input": {"command": f"mysql --password {sec} -h db"},
            },
            {
                "tool_name": "Bash",
                "tool_input": {"command": f"curl -u {alice} https://x"},
            },
            {
                "tool_name": "Bash",
                "tool_input": {"command": f"curl --user '{bob}' x"},
            },
            {
                "tool_name": "Bash",
                "tool_input": {
                    "command": f'curl -H "Authorization: Basic {basic}" https://x'
                },
            },
            {
                "tool_name": "Bash",
                "tool_input": {
                    "command": "echo '" + json.dumps({"password": pw}) + "' | api"
                },
            },
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                self.seen.unlink(missing_ok=True)
                done = self.run_wrapper(gate, payload={**payload, "cwd": str(self.tmp)})
                self.assertEqual(done.returncode, 0, done.stderr)
                prompt = json.loads(self.seen.read_text())["stdin"]
                log = (
                    (self.tmp / "state" / "ask-explainer.log")
                    .read_text()
                    .splitlines()[-1]
                )
                for secret in (*secrets, basic):
                    self.assertNotIn(secret, prompt)
                    self.assertNotIn(secret, log)
                self.assertIn("***", prompt)

    def test_other_auth_schemes_bare_userinfo_and_argv_pairs_are_masked(self):
        ask = {"hookSpecificOutput": {"permissionDecision": "ask"}}
        gate = self.gate(f"print({json.dumps(ask)!r})")
        # Fake values, assembled at runtime so secret scanners do not flag this file.
        t1, t2, t3, t4, t5, t6, t7 = (
            "tok3n-" + "one",
            "ap1key-" + "two",
            "cust0m-" + "three",
            "us3rinfo-" + "four",
            "argv-" + "five",
            "argv-" + "six",
            "jsonargv-" + "seven",
        )
        payloads = (
            ("Bash", {"command": f'curl -H "Authorization: Token {t1}" https://x'}),
            ("Bash", {"command": f"curl -H 'authorization: ApiKey {t2}' https://x"}),
            ("Bash", {"command": f'http x "Authorization:X-Custom-Scheme {t3}"'}),
            (
                "Bash",
                {"command": "echo '" + json.dumps({"Authorization": f"Token {t1}"})},
            ),
            ("Bash", {"command": f"git clone https://{t4}@github.com/o/r"}),
            ("Bash", {"command": f"tool --api-key {t5} run"}),
            ("Bash", {"command": f'echo \'["--token", "{t7}"]\' | api'}),
            ("mcp__x__run", {"argv": ["cli", "--token", t6, "--verbose"]}),
            ("mcp__x__run", {"args": ["--api-key", t5]}),
        )
        for tool, tool_input in payloads:
            with self.subTest(tool_input=tool_input):
                self.seen.unlink(missing_ok=True)
                done = self.run_wrapper(
                    gate,
                    payload={
                        "tool_name": tool,
                        "tool_input": tool_input,
                        "cwd": str(self.tmp),
                    },
                )
                self.assertEqual(done.returncode, 0, done.stderr)
                prompt = json.loads(self.seen.read_text())["stdin"]
                log = (
                    (self.tmp / "state" / "ask-explainer.log")
                    .read_text()
                    .splitlines()[-1]
                )
                for secret in (t1, t2, t3, t4, t5, t6, t7):
                    self.assertNotIn(secret, prompt)
                    self.assertNotIn(secret, log)
                self.assertIn("***", prompt)
        # Innocent argv neighbours and flags are left alone.
        self.seen.unlink(missing_ok=True)
        done = self.run_wrapper(
            gate,
            payload={
                "tool_name": "mcp__x__run",
                "tool_input": {"argv": ["cli", "--verbose", "keep-me"]},
                "cwd": str(self.tmp),
            },
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("keep-me", json.loads(self.seen.read_text())["stdin"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
