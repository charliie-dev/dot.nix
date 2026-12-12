-- Rex 設定:快捷鍵沿用 ghostty 的 cmd+s 前綴(../ghostty/config),
-- close tab、sidebar、popup 也掛在同一個前綴下。
-- 驗證:rex config check;home-manager switch 後會自動 rex config reload。
-- 注意:在 app 用 Change Shortcut… 設的快捷鍵優先於本檔。

local terminal = "com.superlogical.terminal"

-- config
rex.bind("cmd+s>r", "client.config.reload")
rex.bind("cmd+s>q", "pane.close")

-- zoom
rex.bind("cmd+s>shift+=", "client.font.increase")
rex.bind("cmd+s>shift+-", "client.font.decrease")
rex.bind("cmd+s>shift+r", "client.font.reset")

-- split
rex.bind("cmd+s>\\", "pane.split", { direction = "right" })
rex.bind("cmd+s>-", "pane.split", { direction = "down" })
rex.bind("cmd+s>e", "pane.balance")

-- split navigation
rex.bind("cmd+s>h", "pane.focus", { direction = "left" })
rex.bind("cmd+s>j", "pane.focus", { direction = "down" })
rex.bind("cmd+s>k", "pane.focus", { direction = "up" })
rex.bind("cmd+s>l", "pane.focus", { direction = "right" })

rex.bind("cmd+s>z", "pane.zoom")

-- resize mode:hjkl 移動分隔線,shift 加大步幅,e 平均,esc/enter 離開。
-- mode 內的鍵和外面的 cmd+s>hjkl 互不影響;exclusive 讓其他鍵(含 cmd+s 序列)
-- 在 mode 內不作用,避免誤打進終端。cmd+s>r 已給 reload,入口用 m(ode)。
rex.mode("resize", { exclusive = true })
rex.bind("cmd+s>m", "client.mode.enter", { name = "resize" })
for _, k in ipairs({ { "h", "left" }, { "j", "down" }, { "k", "up" }, { "l", "right" } }) do
	rex.bind("resize/" .. k[1], "pane.resize", { direction = k[2] })
	rex.bind("resize/shift+" .. k[1], "pane.resize", { direction = k[2], amount = 15 })
end
rex.bind("resize/e", "pane.balance")
rex.bind("resize/enter", "client.mode.exit")

-- tab
rex.bind("cmd+s>t", "client.tab.new")
rex.bind("cmd+s>shift+q", "client.tab.close")
rex.bind("cmd+s>]", "client.tab.next")
rex.bind("cmd+s>[", "client.tab.previous")
rex.bind("cmd+s>,", "client.tab.move.backward")
rex.bind("cmd+s>.", "client.tab.move.forward")

-- tab navigation
for i = 1, 9 do
	rex.bind("cmd+s>" .. i, "client.tab.goto", { index = i })
end

-- session 與 sidebar
rex.bind("cmd+s>s", "session.switch")
rex.bind("cmd+s>b", "client.sidebar.toggle")

-- command palette
rex.bind("cmd+s>p", "client.palette.toggle")

-- search
rex.bind("cmd+s>/", "client.find.open")
rex.bind("cmd+s>n", "client.find.next")
rex.bind("cmd+s>shift+n", "client.find.previous")

-- popup:對應 ghostty 的 quick terminal。
-- 在目前 tab 上開 80% 浮動層,cwd 跟著 focused pane,程式結束就關閉。
-- 焦點已在浮動層裡時改為關閉該層,所以同一組鍵可開可關(cmd+s>q 也行)。
-- 用 process 的 cwd 而非 pwd:zsh 沒回報 OSC 7 時 pwd 是空的。

-- block 所在的浮動層 id;在 tiled layout 裡或找不到時回傳 nil。
local function floating_layer_of(block_id)
	local view = rex.session.view({})
	for _, w in ipairs(view and view.windows or {}) do
		for _, layer in ipairs(w.layers or {}) do
			if layer.kind ~= "tiled" then
				for _, b in ipairs(layer.blocks or {}) do
					if b.block_id == block_id then
						return layer.layer_id
					end
				end
			end
		end
	end
end

rex.action({
	name = "popup",
	title = "Toggle Popup",
	description = "Open a floating terminal over the current tab, or close the one that has focus; without a command it runs a shell.",
	args = { command = "array?" },
	run = function(ctx, args)
		local cwd
		if ctx.block_id ~= nil then
			local layer = floating_layer_of(ctx.block_id)
			if layer ~= nil then
				local _, err = rex.session.close_layer({ layer_id = layer })
				if err ~= nil then
					error(err, 0)
				end
				return
			end
			local p = rex.block.call(terminal, "process", { block_id = ctx.block_id })
			cwd = p and p.foreground and p.foreground.cwd
		end
		local _, err = rex.session.new_layer({
			bounds = { 0.1, 0.1, 0.8, 0.8 },
			focus = true,
			layout = rex.layout.block({
				flavor = terminal .. ".shell",
				options = { command = args.command, cwd = cwd },
			}),
		})
		if err ~= nil then
			error(err, 0)
		end
	end,
})

rex.bind("cmd+s>`", "popup")
rex.bind("cmd+s>g", "popup", { command = { "lazygit" } })
rex.bind("cmd+s>d", "popup", { command = { "lazydocker" } })
rex.bind("cmd+s>y", "popup", { command = { "yazi" } })

-- Claude Code API 錯誤自動續跑:agent-hooks 的 api-error-auto-continue 在 StopFailure 判斷
-- 錯誤可重試後,以 `rex do agent_auto_continue -b <該 pane> session=<Claude Code session>` 呼叫;
-- 該 session 正常結束一輪後以 agent_auto_continue_reset 歸零。何時送、送什麼、最多幾次都在這裡設定,hook 只判斷錯誤類型。
local auto_continue = {
	enabled = true,
	-- 送進 Claude Code 輸入框的文字,後面自動加 Enter
	text = "繼續原本的工作。(上一輪因 API 錯誤中斷,不是任務完成)",
	-- server_error / overloaded / 串流中斷:幾秒後送出
	delay = 3,
	-- 中繼站串流開始後才回的暫時性容量過載(error=unknown):等久一點再送
	overload_delay = 15,
	-- 上游 429:hook 依錯誤訊息算出可重試的時間,這裡是上限(秒)
	rate_limit_max_delay = 960,
	-- 連續自動續跑的上限;每個 Claude Code session 分開計(沒給 session 時以 pane 計),
	-- 該 session 正常結束一輪或 config reload 後歸零
	max_consecutive = 2,
}
local auto_continue_count = {}

local function count_key(ctx, args)
	if type(args.session) == "string" and args.session ~= "" then
		return "session:" .. args.session
	end
	return ctx.block_id
end

-- 該 pane 的 Claude Code 是否正在工作或等使用者回應;是的話就不打字。
local function agent_busy(session_id, block_id)
	local st = rex.call("block.method", {
		session_id = session_id,
		block_id = block_id,
		method = "program_status",
	})
	for _, r in ipairs(st and st.records or {}) do
		if r.effective_app == "claude-code" and (r.state == "working" or r.state == "blocked") then
			return true
		end
	end
	return false
end

-- 第一段:決定這次要不要續跑、等幾秒。init.lua 的 action 沒有計時器(rex.after 只在
-- rex do 的腳本裡有),所以由 hook 的背景程序等完再呼叫 agent_auto_continue_send。
rex.action({
	name = "agent_auto_continue",
	title = "Claude Code: Schedule Continue After API Error",
	description = "Count one automatic continue for this Claude Code session and return how many seconds to wait, at most max_consecutive times in a row.",
	args = { kind = "string?", delay = "number?", session = "string?" },
	run = function(ctx, args)
		if not auto_continue.enabled then
			return { action = "disabled" }
		end
		local block = ctx.block_id
		if block == nil or ctx.session_id == nil then
			return { action = "no_block" }
		end
		local key = count_key(ctx, args)
		local count = auto_continue_count[key] or 0
		if count >= auto_continue.max_consecutive then
			return { action = "cap_reached", count = count }
		end
		auto_continue_count[key] = count + 1
		local delay = auto_continue.delay
		if args.kind == "rate_limit" then
			delay = math.min(math.max(tonumber(args.delay) or 30, delay), auto_continue.rate_limit_max_delay)
		elseif args.kind == "transient_overload" then
			delay = math.max(auto_continue.overload_delay, delay)
		end
		return { action = "scheduled", count = count + 1, delay = delay }
	end,
})

-- 第二段:等完之後送字,但 Claude Code 正在工作或等使用者回應時不打字。
rex.action({
	name = "agent_auto_continue_send",
	title = "Claude Code: Send Continue Text",
	run = function(ctx)
		if not auto_continue.enabled then
			return { action = "disabled" }
		end
		local block, session = ctx.block_id, ctx.session_id
		if block == nil or session == nil then
			return { action = "no_block" }
		end
		if agent_busy(session, block) then
			return { action = "skipped_busy" }
		end
		rex.call("block.method", {
			session_id = session,
			block_id = block,
			method = "write",
			args = { data = auto_continue.text .. "\r" },
		})
		return { action = "sent" }
	end,
})

rex.action({
	name = "agent_auto_continue_reset",
	title = "Claude Code: Reset Auto-Continue Count",
	args = { session = "string?" },
	run = function(ctx, args)
		if ctx.block_id ~= nil then
			auto_continue_count[count_key(ctx, args)] = nil
		end
		return { action = "reset" }
	end,
})
