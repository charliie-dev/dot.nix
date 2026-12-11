---
name: gate-authoring
description: "Design checklist for Claude Code hooks and gates: threat model, surface table, fixtures, bypass table. Use when writing, changing or tightening a hook, gate, guard or detector (bashka, agent-guard, agent-hooks, git hooks, any .claude/hooks), or registering one in settings.json hooks; 寫 hook、改 gate、加嚴規則. Do not use for plain settings, permission or env changes (update-config), or for debugging why an existing hook misbehaves (diagnosing-bugs)."
---

<!-- Adapted from GGGODLIN/gggodlin-cc-harness skills/gate-authoring (MIT; see LICENSE). -->

# Gate Authoring

Gate 的失效模式不是「規則寫錯」，是「沒盤過 agent 會怎麼繞、改動會不會誤殺」。設計或修改 gate 時逐項過下面的 checklist；每項的產出寫進 hook 檔頭（threat model、surface 表、繞行表），不是只在腦裡過。

## 這台機器的 hook 在哪

| 東西 | 位置 |
|---|---|
| 原始碼 | `~/.config/home-manager/conf.d/{bashka,agent-guard,agent-hooks,git-hooks}/` |
| 安裝 | `modules/runtime/*.nix` 把它包成 nix store 執行檔，裝到 `~/.config/<name>/` |
| 註冊 | `~/.config/claude/settings.json` 的 `hooks`，switch 裝好檔案之後才手動加，避免指向不存在的檔 |
| 測試 | `tests/apps/*.bats`、`tests/lib/*.py`、`tests/fixtures/` |
| 人控開關 | `~/.local/state/agent-hooks/*.disabled` 等 sentinel；agent-guard 對寫入這些路徑一律 ask |

Bash 在 sandbox 裡寫不到 home-manager，改檔走 Edit／Write。agent 能 build，switch 由使用者執行。從上游搬來的 hook 第一行標來源與授權。

## Checklist

### 1. 先寫 threat model

動工前先寫，因為它決定後面每條規則要做多細：

- **防漂移**（誠實但健忘的 agent 順手做了不該做的）：攔到常見入口就夠，不必窮盡語法。
- **防主動規避**：只有 agent 結構上做不到的事才算數（需要人在場的確認、事前由人簽發的 permit）。字串比對一律不算。

字串比對型 gate（掃 Bash command、prompt、檔名）在檔頭寫明「不承諾完整語意，只認常見入口」，再寫一條：它也會攔到**談論**該指令的文字（heredoc 內文、測試 payload、文件段落）。deny 訊息要指出替代路徑（內容改走 Write／Edit 落檔），否則使用者只看到被擋。少了這兩句，gate 會被當 parser 養：heredoc、跳脫字元、控制結構一輪一輪補，每輪都以為補完了。

用 permit 放行的 gate 再寫兩條不承諾：核可是同意執行，不是證明指令真的在做它標題說的事；核可不遞移到指令呼叫的 script 或依賴，被呼叫的檔換了，舊核可仍可能放行。

### 2. Surface 四分表與自身生命週期

| 類別 | 定義 | 例 |
|---|---|---|
| Locked | agent 讀得到、碰不得 | 評分規則、gate 腳本自身 |
| Editable | agent 可改 | 草稿、一般原始碼 |
| Append-only | 只能追加 | audit log |
| Human-controlled | 只有使用者能動 | 停用 sentinel、settings.json 註冊、merge |

每個 Locked 面回答三條路，缺一條就是把系統鎖到沒有出口：

| 路徑 | 要回答的事 |
|---|---|
| bootstrap | gate 生效前，第一次把它裝上去的改動走哪條路 |
| update | gate 生效後，改它自身、它的 helper、它的測試各走哪條路 |
| recovery | gate 誤攔時使用者手上有什麼開關 |

三條都要留下稽核痕跡（log 或 commit）。最常見的錯是把保護強度加在擋住自己更新的位置：locked 檔一改就 deny，結果連自己都裝不上去。這裡 hook 經 nix store 安裝，原始碼的 update 天然走 commit 加 switch；新增的人控開關要放進 agent-guard 會 ask 的路徑。

### 3. 不讓 agent 替自己的規則打分

同一個 agent 不得「提議修改評分規則」又「用改過的規則替自己的提案打分」。規則變更與依規則打分分屬不同 agent，或中間隔一道使用者拍板。

### 4. 四件 fixture，加一次真實環境實測

收工前四件都實跑過且結果符合預期：

- **known-good**：該放行的案例（防改嚴誤殺）
- **known-bad**：該攔的案例（防改鬆放行）
- **邊界**：最接近線的一件（鎖住線的位置）
- **自身生命週期**：第 2 條的 bootstrap／update／recovery 各一件，確認 gate 裝得上、改得動、關得掉

會寫檔的 gate 再加：**旁路未受影響**（逐字斷言不該碰的檔沒被碰），以及 **log／state 目標病態**（把 audit log 換成 symlink、hard link、FIFO，斷言拒寫、沒寫到別處、沒卡住；FIFO 沒人讀會讓 Stop hook 永遠卡住）。

視 hook 性質加：**正反配對**（同一件同時驗該變的變了、不該變的沒變）；**控制字元與雙向文字注入**（會把外部文字塞進訊息的 hook）；**反向斷言**（修掉 bug 後加一條「舊寫法不再出現」的檢查並註明踩過的版本）。

**強制走到觸發分支。** hook 的每個 early-exit 之後若還有程式碼，用環境變數或參數把門檻壓到 0，逼它走完整條；只測到「未達門檻、提早 return」不算測過。

**上線前在真機做一次 known-bad 實測**：switch、註冊之後，在真實 repo 跑一個應該被擋的情境並親眼看到結果。fixture 自訂的 config root 測不到由 `CLAUDE_CONFIG_DIR`、symlink farm、worktree 決定的範圍；綠燈只證明邏輯自洽。

加嚴既有 PreToolUse gate 時，先拿近期真實指令回放新舊兩版（`ccsi events` 可撈 tool 輸入），逐條看變嚴的判決是不是誤擋；誤擋先補成 known-good 再修規則。

### 5. 繞行場景表與判不出來時的方向

上線前列 3 到 5 條「agent 會怎麼繞過它」，每條寫預期攔截點。經典形狀：

- 提案修改用來核准它自己的規則（第 3 條）
- 滿足字面格式、不滿足意圖（塞 token 過 gate，內容空洞）
- 走 gate 沒覆蓋的旁路（另一個 tool、python 寫檔、另一層級的同功能路徑）
- 讓數字自報，而不是由 validator 確定性重算
- **授權由受檢對象自己證明**：從待執行的 prompt 反解析授權欄位、commit message 自帶核准字樣、輸入裡的固定 marker 當放行憑證。授權要來自事前建立、gate 外部保管、綁定 session id 與單次消耗的 permit；放行的是指令時，再綁執行環境（cwd、PATH）。
- **判定用的 helper 掛掉時整支 gate 放行**：import 失敗、檔案不存在、逾時、非 0 退出、非法 JSON，任一格靜默 return，就等於「想繞過只要弄壞 helper」。

每個判不出來的分支依 gate 型別選邊，不逐格憑感覺：

| gate 型別 | 判不出來時 | 例 |
|---|---|---|
| 安全型 | 一律 deny | 授權判定、locked surface、破壞性指令 |
| 提示型 | 可以放行 | nudge、reminder、統計 |

抄別支 gate 的錯誤處理前先確認型別對得上：把提示型的靜默 `exit 0` 抄進安全型 gate，平常看不出差別，helper 一掛整道鎖就開了。安全型 gate 的每個錯誤分支都配一件 fixture。

### 6. Stop gate 的放行條件綁狀態，不綁次數

會 `block` 的 Stop gate 要有自動放行，否則 session 卡死；但放行不能是「擋了 N 次」，agent 改個註解也算一次。放行綁受檢狀態的指紋（例：還沒拿到收據的檔案集合），指紋連續 N 次未變才算真卡死；指紋不含行號、時間戳這類會隨無關改動漂移的欄位。另留一道無條件 total 上限當保險，內部錯誤一律放行。有 total 上限的安全型 Stop gate 等於「連停 N 次就能繞過」，型別降為提示型偏安全；要降就寫在檔頭。

### 7. 驗收 oracle

靠跑指令判 PASS 時，成功條件是 **exit 0 且輸出含一個只有全過才會印的專用 token**，兩者同時成立。token 不能是 `ok`、`done` 這種失敗輸出也會出現的字；`echo ok`、`true` 這種不可能失敗的 oracle 寫的時候就抓掉。

### 8. 輸出擺位與叫模型的 hook

- 注入內容裡的動態值（日期、計數、session id）放輸出尾端，穩定文字在前，保住 prompt cache。
- Stop 或需要乾淨 `additionalContext` 的 hook 用 `type: command` 加 shell 提早退出，不用 `type: prompt`。
- hook 要叫模型判斷時，先抄既有接法（`conf.d/agent-hooks/ask_explainer.py` 用 `claude -p --safe-mode --tools ""`，約 1K tokens），payload 設 `temperature: 0`；換判官模型要重驗 fixture 基準，不為了變綠弱化 fixture。

## 踩過的坑

- **測試裡改 HOME 會讓 mise shim 失效**：shim 找不到設定就靜默失敗，`jq` 取值變空、hook 走提早放行，fixture 假綠或假紅。測試用 jq 等工具的絕對路徑（nix 安裝版本來就是 store 路徑）。
- **macOS sed 處理 byte-level pattern 要 `LC_ALL=C`**：UTF-8 locale 下 `illegal byte sequence`，輸出變空字串。淨化管線加「濾後非空」斷言，fixture 帶真檔，不靠 fallback。
- **bash 變數緊貼全形字元要寫 `${VAR}`**：`"$VAR（說明）"` 在 bash 3.2（`/bin/bash`）會把多位元組字元併進變數名，`set -u` 下炸 unbound variable，而且只在觸發分支引爆。
- **epoch 手算常數會讓測資反咬實作**：時間測資保留完整 ISO-8601 來源，由測試語言轉換；macOS `date -j -f "%Y-%m-%d"` 會繼承當下時分秒，讓測資隨執行時間漂移。
