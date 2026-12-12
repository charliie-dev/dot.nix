"""Fixtures for conf.d/agent-hooks/model_routing_gate.py, run by tests/apps/model-routing-gate.bats."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GATE = (
    Path(__file__).resolve().parents[2]
    / "conf.d"
    / "agent-hooks"
    / "model_routing_gate.py"
)


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.state = self.tmp / "state"
        self.config = self.tmp / "claude"
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": os.environ.get("HOME", ""),
            "MODEL_ROUTING_GATE_STATE_DIR": str(self.state),
            "CLAUDE_CONFIG_DIR": str(self.config),
        }

    def run_gate(self, payload, env=None):
        r = subprocess.run(
            [sys.executable, "-IS", str(GATE)],
            input=payload if isinstance(payload, str) else json.dumps(payload),
            capture_output=True,
            text=True,
            env={**self.env, **(env or {})},
            timeout=20,
            check=False,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else None

    def agent(self, **ti):
        ti.setdefault("prompt", "do the thing")
        ti.setdefault("description", "short task")
        return self.run_gate(
            {"session_id": "s", "tool_name": "Agent", "tool_input": ti}
        )

    def workflow(self, script=None, cwd=None, **ti):
        if script is not None:
            ti["script"] = script
        return self.run_gate(
            {
                "session_id": "s",
                "tool_name": "Workflow",
                "tool_input": ti,
                "cwd": str(cwd or self.tmp),
            }
        )

    def denied(self, out):
        return out is not None and out["permissionDecision"] == "deny"

    # ---- known-good ------------------------------------------------------------------------

    def test_agent_calls_with_a_model_or_their_own_definition_pass(self):
        self.assertIsNone(self.agent(subagent_type="general-purpose", model="sonnet"))
        self.assertIsNone(self.agent(model="haiku"))
        self.assertIsNone(self.agent(subagent_type="Explore"))
        self.assertIsNone(self.agent(subagent_type="claude-code-guide"))
        self.assertIsNone(
            self.agent(model="fable", description="deep <fable-ok: opus failed twice>")
        )
        self.assertIsNone(
            self.agent(
                subagent_type="fork", description="<fork-ok: needs the whole thread>"
            )
        )
        self.assertIsNone(
            self.run_gate({"tool_name": "Bash", "tool_input": {"command": "ls"}})
        )

    def test_workflow_scripts_naming_a_model_pass(self):
        script = """
export const meta = { name: 'x', description: 'agent() in a string is not a call' }
// agent('in a comment')
await agent('judge', { model: 'opus', schema: S })
await agent('typed', { agentType: 'Explore' })
await agent('spread', { ...base })
await agent('variable opts', opts)
await obj.agent('method call')
await agent('opt out')  // workflow-routing-gate-ignore
const p = `template ${'agent("x")'} text`
"""
        self.assertIsNone(self.workflow(script))

    def test_a_comment_before_a_key_or_spread_does_not_hide_it(self):
        scripts = (
            "await agent('x', {\n  // cheap is fine\n  model: 'haiku',\n})\n",
            "await agent('x', { label: 'l', // note\n  model: 'sonnet' })\n",
            "await agent('x', { /* shared */ ...base })\n",
            "await agent('x', { /* typed */ agentType: 'Explore' })\n",
            "await agent('x', { /* q */ 'model': 'opus' })\n",
        )
        for script in scripts:
            with self.subTest(script=script):
                self.assertIsNone(self.workflow(script))

    # ---- known-bad -------------------------------------------------------------------------

    def test_agent_without_model_is_denied_with_the_rule(self):
        for ti in ({"subagent_type": "general-purpose"}, {}, {"model": "  "}):
            with self.subTest(ti=ti):
                out = self.agent(**ti)
                self.assertTrue(self.denied(out))
                self.assertIn("沒寫 model", out["permissionDecisionReason"])
                self.assertIn("haiku", out["permissionDecisionReason"])

    def test_fork_and_fable_need_a_reason(self):
        self.assertIn(
            "fork", self.agent(subagent_type="fork")["permissionDecisionReason"]
        )
        self.assertTrue(self.denied(self.agent(model="fable")))
        self.assertTrue(self.denied(self.agent(model="claude-fable-5-2")))

    def test_fable_needs_a_reason_on_any_subagent_type(self):
        for kind in ("code-reviewer", "Explore"):
            with self.subTest(kind=kind):
                out = self.agent(subagent_type=kind, model="fable")
                self.assertTrue(self.denied(out))
                self.assertIn("fable", out["permissionDecisionReason"])
                self.assertIsNone(
                    self.agent(
                        subagent_type=kind,
                        model="fable",
                        description="<fable-ok: opus missed it twice>",
                    )
                )

    def test_workflow_fable_literal_needs_a_reason(self):
        bad = (
            "await agent('a', { model: 'fable' })\n"
            "await agent('b', {\n  label: 'l',\n  model: \"claude-fable-5-2\",\n})\n"
            "await agent('c', { model: `fable` })\n"
        )
        out = self.workflow(bad)
        self.assertTrue(self.denied(out))
        self.assertIn("fable", out["permissionDecisionReason"])
        self.assertIn("行號：1, 2, 6", out["permissionDecisionReason"])
        ok = (
            "await agent('a', { model: 'fable' })  // <fable-ok: opus failed twice>\n"
            "await agent('b', {\n  model: 'fable', // <fable-ok: user approved it>\n})\n"
            "await agent('c', { model: pick })\n"
            "await agent('d', { model: `${tier}` })\n"
            "await agent('e', { model: 'opus', label: 'fable' })\n"
            "await agent('f', { model: 'fable' })  // workflow-routing-gate-ignore\n"
        )
        self.assertIsNone(self.workflow(ok))
        self.assertIsNone(
            self.workflow(bad, description="<fable-ok: user approved fable>")
        )
        self.assertTrue(
            self.denied(self.workflow(bad, description="<fable-ok: short>"))
        )

    def test_workflow_agent_calls_without_a_model_are_listed(self):
        script = "await agent('one arg')\nawait agent('x', { schema: S, label: 'l' })\nawait agent('ok', { model: 'sonnet' })\n"
        out = self.workflow(script)
        self.assertTrue(self.denied(out))
        self.assertIn("缺漏行號：1, 2", out["permissionDecisionReason"])
        # A key that only appears inside a comment or a string does not count.
        commented = "await agent('x', {\n  // model: 'haiku',\n  label: 'model: x' })\n"
        self.assertTrue(self.denied(self.workflow(commented)))

    # ---- boundary --------------------------------------------------------------------------

    def test_reason_length_boundary(self):
        self.assertIsNone(
            self.agent(subagent_type="fork", description="<fork-ok: 12345678>")
        )
        self.assertTrue(
            self.denied(
                self.agent(subagent_type="fork", description="<fork-ok: 1234567>")
            )
        )
        self.assertTrue(
            self.denied(
                self.agent(model="fable", description="<fork-ok: wrong marker name>")
            )
        )

    def test_workflow_script_from_path_and_saved_name(self):
        bad = "await agent('x')\n"
        path = self.tmp / "wf.js"
        path.write_text(bad)
        self.assertTrue(self.denied(self.workflow(scriptPath=str(path))))
        saved = self.config / "workflows"
        saved.mkdir(parents=True)
        (saved / "nightly.js").write_text(bad)
        self.assertTrue(self.denied(self.workflow(name="nightly")))
        project = self.tmp / "proj" / ".claude" / "workflows"
        project.mkdir(parents=True)
        (project / "local.js").write_text(bad)
        self.assertTrue(self.denied(self.workflow(name="local", cwd=self.tmp / "proj")))
        self.assertIsNone(self.workflow(name="../wf"))

    # ---- own lifecycle and failures --------------------------------------------------------

    def test_undecidable_input_passes(self):
        self.assertIsNone(self.run_gate("not json"))
        self.assertIsNone(self.run_gate({"tool_name": "Agent", "tool_input": "x"}))
        self.assertIsNone(self.workflow(scriptPath=str(self.tmp / "missing.js")))
        self.assertIsNone(self.workflow(name="unknown"))

    def test_sentinel_and_env_disable(self):
        self.assertTrue(self.denied(self.agent()))
        self.assertIsNone(
            self.run_gate(
                {"tool_name": "Agent", "tool_input": {}},
                env={"MODEL_ROUTING_GATE_DISABLE": "1"},
            )
        )
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "model-routing-gate.disabled").write_text("")
        self.assertIsNone(self.agent())

    def test_denies_are_audited_and_a_linked_log_is_refused(self):
        self.agent()
        rows = [
            json.loads(x)
            for x in (self.state / "model-routing-gate.jsonl").read_text().splitlines()
        ]
        self.assertEqual(rows[-1]["rule"], "missing-model")
        victim = self.tmp / "victim"
        victim.write_text("keep")
        (self.state / "model-routing-gate.jsonl").unlink()
        (self.state / "model-routing-gate.jsonl").symlink_to(victim)
        self.assertTrue(self.denied(self.agent()))
        self.assertEqual(victim.read_text(), "keep")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
