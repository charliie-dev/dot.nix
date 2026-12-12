"""Fixtures for the agent_auto_continue actions in modules/apps/rex/init.lua, run by
tests/apps/rex-auto-continue.bats.

init.lua is loaded into a plain Lua interpreter (REX_TEST_LUA, else `lua` on PATH) with a mock
`rex` global: program_status, process and write answer from a scripted world, so nothing reaches
a real Rex server or pane. Each case prints one JSON line per action result.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INIT = Path(__file__).resolve().parents[2] / "modules" / "apps" / "rex" / "init.lua"
LUA = os.environ.get("REX_TEST_LUA") or shutil.which("lua")

PRELUDE = r"""
local world = { records = {}, fg = nil, writes = {} }
local actions = {}
local function noop() end
rex = setmetatable({
	bind = noop,
	mode = noop,
	action = function(a) actions[a.name] = a end,
	layout = { block = noop },
	session = { view = function() return {} end, new_layer = noop, close_layer = noop },
	call = function(name, p)
		assert(name == "block.method", "unexpected rex.call " .. tostring(name))
		if p.method == "program_status" then
			return { records = world.records }
		elseif p.method == "process" then
			return { foreground = world.fg and { name = "claude", pid = world.fg } or nil }
		elseif p.method == "write" then
			world.writes[#world.writes + 1] = p.args.data
			return {}
		end
		error("unexpected block method " .. tostring(p.method))
	end,
}, { __index = function(_, k) error("rex." .. k .. " is not mocked", 2) end })
rawset(rex, "block", {
	call = function(_, method, a)
		return rex.call("block.method", { method = method, block_id = a.block_id })
	end,
})
dofile(arg[1])

local ctx = { block_id = "block:00000000-0000-0000-0000-000000000000", session_id = "s" }
local function enc(v)
	if type(v) == "table" then
		local keys, parts = {}, {}
		for k in pairs(v) do keys[#keys + 1] = tostring(k) end
		table.sort(keys)
		for _, k in ipairs(keys) do parts[#parts + 1] = string.format("%q:%s", k, enc(v[k])) end
		return "{" .. table.concat(parts, ",") .. "}"
	elseif type(v) == "string" then
		return string.format("%q", v)
	elseif v == nil then
		return "null"
	end
	return tostring(v)
end
local function run(name, args)
	local r = actions[name].run(ctx, args or {})
	r = r or {}
	r.writes = #world.writes
	print(enc(r))
end
local function agent(pid, state, id)
	return { app = "claude-code", effective_app = "claude-code", id = id, owner = { name = "claude", pid = pid }, state = state }
end
"""


@unittest.skipIf(
    LUA is None, "no Lua interpreter (set REX_TEST_LUA or put lua on PATH)"
)
class AutoContinue(unittest.TestCase):
    def lua(self, body: str) -> list[dict]:
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "case.lua"
            script.write_text(PRELUDE + body)
            r = subprocess.run(
                [LUA, str(script), str(INIT)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
            )
        self.assertEqual(r.returncode, 0, r.stderr)
        return [json.loads(line) for line in r.stdout.splitlines()]

    # ---- B: the cap counts per Claude Code session -----------------------------------------

    def test_a_new_session_in_the_same_pane_is_not_capped(self):
        out = self.lua(
            """
world.records = { agent(100, "idle") }
run("agent_auto_continue", { kind = "overloaded", session = "A" })
run("agent_auto_continue", { kind = "overloaded", session = "A" })
run("agent_auto_continue", { kind = "overloaded", session = "A" })
world.records = { agent(200, "idle") }
run("agent_auto_continue", { kind = "overloaded", session = "B" })
run("agent_auto_continue_reset", { session = "A" })
run("agent_auto_continue", { kind = "overloaded", session = "A" })
"""
        )
        self.assertEqual(
            [r["action"] for r in out],
            [
                "scheduled",
                "scheduled",
                "cap_reached",
                "scheduled",
                "reset",
                "scheduled",
            ],
        )
        self.assertEqual(out[3]["count"], 1)
        self.assertEqual(out[5]["count"], 1)

    def test_reset_of_one_session_leaves_another_capped(self):
        out = self.lua(
            """
world.records = { agent(100, "idle") }
run("agent_auto_continue", { session = "A" })
run("agent_auto_continue", { session = "A" })
run("agent_auto_continue_reset", { session = "B" })
run("agent_auto_continue", { session = "A" })
"""
        )
        self.assertEqual(out[-1]["action"], "cap_reached")

    # ---- A: schedule records the agent, send requires the same one -------------------------

    def test_schedule_returns_the_agent_pid_and_needs_an_agent(self):
        out = self.lua(
            """
world.records = { agent(100, "idle", "worker1"), agent(100, "idle") }
run("agent_auto_continue", { kind = "rate_limit", delay = 120, session = "A" })
world.records = {}
run("agent_auto_continue", { session = "B" })
"""
        )
        self.assertEqual(
            (out[0]["action"], out[0]["pid"], out[0]["delay"]), ("scheduled", 100, 120)
        )
        self.assertEqual(out[1]["action"], "no_agent")

    def test_send_types_only_into_the_same_idle_or_errored_foreground_agent(self):
        out = self.lua(
            """
world.records, world.fg = { agent(100, "idle") }, 100
run("agent_auto_continue_send", { pid = 100 })
world.records = { agent(100, "error") }
run("agent_auto_continue_send", { pid = 100 })
"""
        )
        self.assertEqual([r["action"] for r in out], ["sent", "sent"])
        self.assertEqual(out[-1]["writes"], 2)

    def test_send_skips_a_gone_replaced_busy_or_background_agent(self):
        out = self.lua(
            """
-- Claude Code left: the pane is back at a shell.
world.records, world.fg = {}, 50
run("agent_auto_continue_send", { pid = 100 })
-- A new Claude Code session (another process) now owns the pane.
world.records, world.fg = { agent(200, "idle") }, 200
run("agent_auto_continue_send", { pid = 100 })
-- Ctrl+G opened an editor: same agent record, but the foreground is nvim.
world.records, world.fg = { agent(100, "idle") }, 300
run("agent_auto_continue_send", { pid = 100 })
-- The user continued by hand and the agent is working (or a worker is blocked).
world.records, world.fg = { agent(100, "working") }, 100
run("agent_auto_continue_send", { pid = 100 })
world.records = { agent(100, "idle"), agent(100, "blocked", "w1") }
run("agent_auto_continue_send", { pid = 100 })
-- No pid from the scheduler.
world.records = { agent(100, "idle") }
run("agent_auto_continue_send", {})
"""
        )
        self.assertEqual(
            [r["action"] for r in out],
            [
                "skipped_gone",
                "skipped_gone",
                "skipped_foreground",
                "skipped_busy",
                "skipped_busy",
                "no_owner",
            ],
        )
        self.assertEqual(out[-1]["writes"], 0)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v", *sys.argv[1:]])
