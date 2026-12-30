# Bedrock API key 與 Doppler

這份整合統一由既有的 `enableSecrets` 控制。所有 `enableSecrets = true` 的主機都部署
Bedrock profiles、程式、非秘密設定與 Claude 分流；停用 secrets 的主機保持停用。
Bedrock key 按使用者決定**不設定到期日**，存於 Doppler
`dot-nix / dev_personal / AWS_BEARER_TOKEN_BEDROCK`。

Grok 由 named provider 按需讀取 key；300 秒是重新讀取的快取時間。
Claude 在每次啟動時取得 key；既有程序持有啟動時的值。日常推論不使用 AWS 管理登入。

Grok launcher 與驗收器會在 client 啟動前額外移除
`INPUT_AWS_BEARER_TOKEN_BEDROCK`、`OPENAI_API_KEY`、`XAI_API_KEY` 與
`GROK_CODE_XAI_API_KEY`，避免 hook／MCP 繼承呼叫端的這些認證變數。
空值也會移除；`TYPESAFE_API_KEY` 保留既有放行行為。

## 操作界線

- Agent 可做公開程式、非秘密設定、build、純假資料測試及去敏結果核對。
- 以下登入、preflight、key 上傳／確認、staging、真實模型測試、設定遷移及 activation，
  由使用者在**自己的另一個 shell** 執行。
- API key 只留在 Doppler、受控 pipe 及程序記憶體。不要把值貼進聊天、argv、`.env`、
  Nix、settings 或日誌，也不要直接執行 `bedrock-api-key` 查看它的 stdout。
- 需要先恢復 `aws-secrets-manager` skill 指引，或明確批准計畫中的 Doppler 限縮例外，
  再開始秘密操作。這不授權 agent 代辦認證。
- 本機使用者、client、設定、plugins/hooks/MCP、proxy/TLS 都在信任範圍內。
  此方案沒有每請求的目的地綁定保證。無到期日的 key 依賴主動撤銷。
- Overlay 不設定 `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB`（會強制 permission mode 為
  `default`），bearer 會進入 Bash、hooks、MCP-stdio 與 LSP 子程序；使用者已接受。
  因此 repo 自帶的設定是否在 trust 後執行，直接決定 bearer 是否交給 repo 的程式。

### `cc` 的 workspace trust 規則

`cc` 會預先寫入 `$PWD` 的 `hasTrustDialogAccepted`，原因是 bypass mode 隱藏 trust
dialog，而未信任的 workspace 會被 Claude Code 靜默停用 statusline 與 hooks。
只有目錄不帶專案設定時才預寫：`$PWD/.claude/settings.json`、
`$PWD/.claude/settings.local.json`，以及 `$PWD` 與每一層上層目錄的 `.mcp.json`
任一存在（含 dangling symlink）且 `$PWD` 尚未信任時，`cc` 不寫 trust，只印一行原因，
交給 Claude 自己的 trust dialog。範圍依 2.1.346 的離線實驗：以 `-p` 在
git repo 子目錄啟動時，只有子目錄的 `.claude/settings.json` hooks 執行，git toplevel
的沒有；`.mcp.json` 則子目錄與 toplevel 兩份都被啟動。普通的 `claude` 不寫 trust。

### Settings overlay 與 managed settings

`--settings` overlay 的優先序高於 user、project、local settings，低於 managed settings。
Overlay 以空字串中和 provider 開關、靜態 AWS credentials、`AWS_PROFILE`、
`AWS_ENDPOINT_URL`、`AWS_ENDPOINT_URL_BEDROCK`、`AWS_ENDPOINT_URL_BEDROCK_RUNTIME`、
各 base URL 與 API key／token，並把頂層 `apiKeyHelper`、`awsAuthRefresh`、
`awsCredentialExport` 設為空字串。2.1.346 離線實驗（假 bearer、本機 listener、
死 proxy，未連 AWS）：user settings 的三個 helper 在有 bearer 時仍會執行；overlay
的空字串讓三者都不執行，且 overlay 通過 schema（overlay 內的 base URL 確實生效）。
同一實驗中 user settings 的 `AWS_ENDPOINT_URL*` 本來就沒有改變任何請求的目的地，
所以這些 endpoint 的空字串中和只是預防，無法觀察到行為差異；`AWS_PROFILE` 的空值
在空 AWS config 下同樣無法觀察。Nix eval 時的 assertion 要求這些鍵為空值，且 overlay
沒有任何 `*BEARER*` 鍵、credential 形式的鍵只能是空值。

Managed settings 會蓋過 overlay，launcher 因此只讀固定的 managed 位置：
`/Library/Application Support/ClaudeCode/managed-settings.json`、同目錄
`managed-settings.d/*.json`，以及 `/Library/Managed Preferences/<user>/` 與
`/Library/Managed Preferences/` 下的 `com.anthropic.claudecode.plist`。任一來源定義
`env`、名稱含 URL 或 proxy 的鍵，或 auth helper 時，launcher 在 exec 前停止
（`managed-settings`），避免日後 MDM 推送的公司 gateway 默默收到個人 bearer。
無法讀取或格式不明確的 managed 來源同樣停止。User／project／local settings 不再掃描，
由 overlay 處理；launcher 也不再於 bootstrap 前後比對設定雜湊（client 在 exec 後才讀
設定，雙重檢查關不掉這段時間差，且一般的 `.claude.json` 改寫會使它拒絕啟動），
也不再稽核 runtime 路徑是否位於 `/nix/store`（實際 client 由 Homebrew Caskroom 解析）。

AWS user／policy／boundary 由 Terraform 管理，步驟位於
`/Users/charles/Work/nics-dp/aws/README.md`。套用前仍須審查 `terraform plan`；
離線契約測試不能替代 AWS 端驗證。

## 公開程式檢查

```sh
mise --cd /Users/charles/.config/home-manager run fmt
mise --cd /Users/charles/.config/home-manager run ci
```

CI 使用明確的 Mac／Linux fixtures，檢查兩個 Bats suites 的執行數及 skips，
並對非 NVIDIA 主機驗證套件、設定檔與分流是否一致依賴 `enableSecrets`。
所有 Python fixtures 都使用假 key、假 binaries／runner 或純訊息解析。
測試不取得真實 Doppler／AWS 秘密；Codex 的既有 sandbox 回歸使用隔離的 HOME。

## 1. Build 與 staging

以下各段在同一個使用者 shell 執行。Build、staging 與 Claude preflight 可在 IAM
更新前完成；它們檢查本機程式與設定。進入秘密操作、真實模型驗收或正式切換前，
須確認 AWS 專案的 Terraform 已套用且 `terraform plan` 沒有變更，並確認寫入者與
runtime 的 Doppler 讀取身分屬於同一 workplace／project／config。

```sh
umask 077
HM=/Users/charles/.config/home-manager
manifest_package=$(nix build --no-link --print-out-paths --impure --expr "
  let f = builtins.getFlake \"git+file://$HM\";
      packages = f.homeConfigurations.\"charles@24041-LABNB01\".config.home.packages;
  in builtins.head (builtins.filter
    (p: (p.name or \"\") == \"bedrock-build-manifest\") packages)")
manifest=$("$manifest_package/bin/bedrock-build-manifest")
grok_config=$(jq -r .grok_config "$manifest")
claude_launcher=$(jq -r .claude_launcher "$manifest")
key_admin=$(jq -r .key_admin "$manifest")
verify=$(jq -r .verify "$manifest")
stage=$(mktemp -d "${TMPDIR:-/tmp}/bedrock-stage.XXXXXX")
"$grok_config" stage "$stage"
"$claude_launcher" --bedrock-preflight
```

`stage` 只建立白名單模型、嚴格 shell policy 與指向 build output 的 provider。
`check`、`stage` 與 `publish` 接受尚未包含 `bedrock-haiku-5.5` 的舊四模型設定；
`check.models_to_add` 列出待新增項目。`stage`／`publish` 只在該 alias 缺席時新增，
使用 Global Haiku 5.5、Tokyo Messages endpoint、`bedrock-doppler`、1M context 及
8192 output tokens；不指定新的 effort。既有 alias 的自訂欄位保留，routing／認證衝突
仍會停止。受控 launcher 與驗收器要求完整五模型設定；先完成 staging／publish 再切換。
`disable` 只停用已有的 aliases，不替舊設定新增 Haiku。
`stage` 與 `publish` 會把 `model.bedrock-grok.reasoning_summary` 設為 `"none"`，
讓 Grok 省略 Bedrock 拒絕的 `reasoning.summary` 請求欄位。受控 Grok launcher 與
驗收器在啟動前要求這個值；缺少或不同值會停止。舊設定仍可供檢視、staging 與遷移。
正式 Grok config 保持原樣直到使用者執行 `publish`。Claude preflight 只讀取 managed
settings 位置，stdout 僅包含白名單 metadata。
遇到衝突先處理指定來源，再重新檢查；保持其他 provider 的秘密與設定分開管理。

Claude launcher 允許一般 client 升級，不再要求每個版本的來源審查或 SHA-256 白名單。
它依 runtime 的 `claude_binary` 與 `PATH` 解析現存、可執行的一般檔案，不讀取或雜湊
binary，也不執行 `--version`；preflight 不再回報 `client_version`。
Client 及其升級來源仍須可信任；新版的原生認證與子程序環境行為不由 launcher 保證，
本文末尾的來源核對僅為歷史紀錄，不是目前的版本准入條件。
區域、四個 model pins 與 overlay env 只在 `runtime.nix` 定義一次；Nix 同時寫出
overlay 與 `runtime.json`，`claude.py` 從 `runtime.json` 讀取，不另存一份。
共用 Sonnet pin 為 `global.anthropic.claude-sonnet-5-5`；官方要求 Claude Code
2.1.284 以上才能使用 Sonnet 5.5，此為相容性資訊，launcher 不強制版本下限。
Grok 的 `bedrock-sonnet-5` 維持 Sonnet 5，IAM policy 同時保留兩個 Sonnet 版本。
Claude Haiku pin 與 Grok `bedrock-haiku-5.5` 共用 `global.anthropic.claude-haiku-5-5`；
Claude 顯示名稱為 `Bedrock Claude Haiku 5.5`。官方要求 Claude Code 2.1.293 以上，
版本下限仍僅作相容性資訊。Opus 預設、Sonnet fallback 與所有既有 effort 選值不變。
`enableSecrets` 控制程式部署；Linux 的 Claude 執行仍會被既有平台檢查拒絕，須另做相容性審查。
它支援 standalone CLI；`--settings`、`--worktree`、remote／host-managed session、
SDK stream-input 等會改變有效來源的參數會停止，須另做相容性審查。
GUI／IDE 只有採同樣受支援的 standalone 呼叫方式時才能使用此 launcher。

`--client-data-url` 與 `CLAUDE_CODE_CLIENT_DATA_URL` 會指定額外的簽章設定來源，
launcher 在 preflight 階段拒絕這些入口。

Shell 的 `claude` 函式依 `CLAUDE_CODE_USE_BEDROCK` 分流。值先去掉 ASCII 空白再判斷：
`1`／`true`／`yes`／`on`（不分大小寫）走 `claude-bedrock`；空值或 `0`／`false`／
`no`／`off` 走一般 `claude`；其他值（含 NBSP、BOM 等非 ASCII 空白）印出錯誤並拒絕
啟動。Claude Code 以 JavaScript `trim()` 判斷，會把 `" true"`、`"yes "` 及前後帶
NBSP／BOM 的值讀成 true；若 zsh 把它當 false，`claude` 會繞過 launcher、以環境中的
AWS credentials 直連 Bedrock，所以無法分類的值一律拒絕。

`ANTHROPIC_BEDROCK_SERVICE_TIER` 可由 shell 或 Claude settings 設定，支援
`default`、`priority`、`flex`、`reserved`；空值依 client 預設處理。
Launcher 保留既有選值，overlay 不替使用者指定 tier。服務等級可能影響優先順序與費率。

## 2. 使用者建立並上傳 key

在 IAM console 的專用 user 建立 Amazon Bedrock API key，選 **Never expires**。
記錄 user ARN、credential ID 與建立日期，確認沒有 `ExpirationDate`，並檢查 boundary／attachments。

上傳器使用使用者自己的 Doppler login 或隱藏輸入的既有 user token。
它要求既有私人 `HOME/.doppler` 目錄及設定檔，並固定 root scope。
必要時由使用者先完成登入與本機設定：

```sh
doppler --config-dir "$HOME/.doppler" --scope / login
doppler --config-dir "$HOME/.doppler" configure flags disable analytics
```

確認目錄及設定檔由自己擁有、沒有其他使用者存取權；有非預期 symlink／權限時先調查。
程式不會初始化、修復或刷新這些認證。完整設定或 audit log／diff 都可能包含秘密，
不要將原始輸出交給 agent。

```sh
"$key_admin" upload
```

工具只詢問 Doppler 認證方式（`LOGIN` 或 `TOKEN`）與完整 key；兩者都經隱藏輸入，
key 只經 stdin 傳給 Doppler 與 Bedrock 檢查，不進 argv。請貼入 key 原值；JSON
envelope、陣列與帶 JSON 引號的值會被拒絕，避免被 Grok 當成 provider 協定資料。
完成後清除一次性剪貼簿。

流程：讀取目前值（回報 `previous_present`）；若已等於候選值，回報 `already_current`
且不寫入。否則先以候選 key 對固定的 `https://bedrock.ap-northeast-1.amazonaws.com`
發一次 `ListInferenceProfiles`（`maxResults=1`，三份 IAM policy 都以 `Resource: "*"`
授權，不產生模型費用），使用 Nix 固定的 curl 與 CA bundle、不讀 `~/.curlrc`、不走
proxy，bearer header 由 stdin 傳入。HTTP 401／403 回報 `candidate_rejected`，其他結果
回報 `candidate_unverified`，兩者都不寫入。通過後寫入，再讀回比對；CLI 失敗但讀回相符
時仍算已提交，讀回不符時為 `unknown`。

非零退出、斷線或 timeout 後，重新執行同一個 `upload` 並提供同一個 key 即是確認：
回報 `already_current` 表示先前的寫入已生效。`may_revoke_keys` 始終為 false；
這份結果不能證明所有 client 已完成遷移。

## 3. 使用者真實驗收

先檢查並關閉測試不需要的自訂 plugins／hooks，保持模型工具權限為唯讀。
基礎 driver 對 Grok 五個模型、Claude 四個模型各送一個提示，模型可能再進行多次呼叫；
主流程上限為每個提示四 turns，按正常模型費率計費。執行 `--run` 代表確認這些測試。
Claude 測試使用 `--strict-mcp-config` 搭配 `--mcp-config '{"mcpServers":{}}'`，
指定符合原生 schema 的空設定，並保留 `Read` 工具限定及 MCP 工具拒絕規則。

```sh
"$verify" "$stage/manifest.json" --run
```

也可分開執行：

```sh
"$verify" "$stage/manifest.json" --client grok --run
"$verify" "$stage/manifest.json" --client claude --run
```

定位問題時可指定單一模型，降低重複請求：

```sh
"$verify" "$stage/manifest.json" --client grok --model bedrock-grok --run
```

失敗摘要會回報固定的 phase／reason、模型 alias、exit code 及已完成模型。
`diagnostics.codes` 與 HTTP status 是從 client 訊息辨識的線索，仍須依實際階段判讀。
`mcp-configuration` 表示辨識到 MCP 設定解析錯誤；`claude-launcher` 表示辨識到
Claude launcher 的錯誤前綴。`key-helper` 也涵蓋 Claude bootstrap 與 key 格式錯誤。
這些欄位僅輸出固定分類；原始錯誤文字與設定值留在短暫的記憶體 buffer。
`diagnostics.parameters` 只列出訊息中可辨識的白名單參數名稱；巢狀工具或輸入欄位
會歸為白名單父欄位，其他名稱省略。Grok 失敗時另回報 `staged_request_settings`，
包含啟動前 staging 的 `reasoning_summary`，以及模型／全域的 `stream_tool_calls`。
設定只回報白名單值、`unset` 或 `other`；這些值描述 staging 檔案，實際 wire 請求仍待確認。
模型不符時的 `diagnostics.model_identity` 回報白名單化的預期／實際模型標籤與值型別，
其他名稱顯示為 `unrecognized`。Grok 可回報本次請求的白名單設定鍵；driver 只接受
該鍵與既有的 model ID 形式，沿用單一 `[1m]` 顯示後綴正規化。其他設定鍵、錯誤 ID
與未知模型仍須拒絕。Claude 路徑繼續要求可核對的 model ID。
Stream 驗收失敗也會保留實際 stdout／stderr 接收資訊；此時 `returncode: 0` 表示 client
程序成功返回，後續內容驗收另有結果。
原始訊息、headers、key 與模型內容不會回印；讀取中的短暫 buffer 只留在記憶體。

Driver 在受控臨時目錄產生未寫入提示的 nonce，要求真實 Read → tool result → 後續回答，
並核對 assistant frame 的模型識別。相對工具路徑以 client 的 fixture 工作目錄解析，
所有路徑都須指向同一個 fixture。它將 raw client 輸出保留在記憶體，只印去敏摘要。
回應 model ID 與 request 的 wire model ID 分開看；輸出的 context windows 也只代表 client 回報值。

完整工具往返後，`client_model_label_verified: true` 表示每個 assistant frame 的標籤
都符合本次請求。只有全部回報可核對的 model ID 時，`response_model_verified` 才為 true。
設定鍵回報會標為 `model_identity_source: "catalog-key"`；混合回報為 `"mixed"`，兩者的
`response_model_verified` 與 `wire_model_id_verified` 都保持 false。此資訊無法排除
client 內部仍沿用相同標籤的 fallback，實際模型／provider 證據仍需補齊。

第一個未完成回應模型 ID 核對的案例會停止後續模型，回報 `base-smoke-partial`，exit code 2。
`base-smoke-passed` 使用 exit code 0；兩種結果都保留 `deployment_ready: false`。
正式切換前須補齊：

- 原生 Claude discovery／GetInferenceProfile／counting，區分正常能力限制與認證錯誤。
- Fable／Opus 實際 1M context budget、request model ID 已移除 `[1m]`。
- Explore／Plan、Haiku、必要插件、fallback 及背景路徑。
- Shell／hook／MCP-stdio 的 key、bootstrap、其他 provider key 缺席布林結果。
- Grok 同程序 warm cache／重新讀取、模型切換及 helper-only cold cache 行為。
- 新舊 key 輪替、舊 key 停用、所有既有 sessions／IDE 的遷移。
- Azure／原 Claude provider、`cc` trust／DNT，以及 generation／policy 回復。

原生 Claude 選單、背景路徑與 cache 等項目需要互動式驗收；不要以新程序的 smoke 成功代替。
秘密隔離探針只能輸出存在布林，不能 dump env 或 Authorization headers。

要獨立確認 AWS CLI 的 bearer metadata API，可在使用者 shell 以空 AWS config 執行：

```sh
doppler_run=$(jq -r .doppler_run "$manifest")
empty_config=$(jq -r .empty_aws_config "$manifest")
empty_credentials=$(jq -r .empty_aws_credentials "$manifest")
env -i HOME="$HOME" PATH="$PATH" \
  AWS_CONFIG_FILE="$empty_config" \
  AWS_SHARED_CREDENTIALS_FILE="$empty_credentials" \
  AWS_EC2_METADATA_DISABLED=true \
  "$doppler_run" bedrock-claude -- aws bedrock get-inference-profile \
  --region ap-northeast-1 \
  --inference-profile-identifier global.anthropic.claude-opus-5-5 \
  --query '{id:inferenceProfileId,status:status}' --output json --no-cli-pager
```

這只驗證 CLI 的那條路徑；原生 Claude 的 API 行為仍須另行核對。

## 4. 協調式正式切換

所有必要 gates 完成後，存檔並關閉受影響 client。先記錄 `home-manager generations`
顯示的目前 generation 路徑，供失敗時回復。排除同時修改 Grok config 的其他程式。

```sh
home-manager generations
review=$("$grok_config" check)
expected_hash=$(printf '%s' "$review" | jq -r .sha256)
"$grok_config" publish --expected-sha256 "$expected_hash"
home-manager switch --flake "$HM#charles@24041-LABNB01"
```

Publisher 更新五個 provider 引用（缺少時只新增 Haiku alias）、新 provider table、有序 shell policy，並將
`model.bedrock-grok.reasoning_summary` 設為 `"none"`；保留其他內容與
mode／owner／ACL／xattrs。`disable` 保留當時的 reasoning summary 設定。
Hash 不符或 metadata 不能保留時停止。
每個 `enableSecrets = true` 的主機都須協調更新 Grok policy，讓 exclude 清單包含
`AWS_BEARER_TOKEN_BEDROCK`。新舊 runner 的 exact-policy 清單必須與 generation 配對；
維護窗口內不要啟動 client。

新 shell 的使用方式：

```sh
grok-bedrock
cct bedrock
claude
claude-bedrock --model fable
claude-bedrock --model opus
claude-bedrock --model sonnet
claude-bedrock --model haiku
grok-bedrock --model bedrock-haiku-5.5
```

原 `grok` 仍经 Azure launcher，可選五個 Bedrock aliases。
`grok-bedrock` 的 Azure fork／其他 provider 輔助功能仍有各自的認證需求。

## 輪替與回復

Key 無到期日；需要輪替時先確認 A 的回復來源，再建立 B。
發布 B 可能影響 Grok 下一次 refresh；Claude 在重啟後取得 B。
由使用者安排存檔／重啟、確認每個目標程序已使用 B，才依 AWS 文件停用 A。

B 有問題且 A 仍有效時，使用者自行取得 A，再以 A 執行一次 `"$key_admin" upload`；
A 同樣須通過 Bedrock 檢查才會寫入。它只 set `AWS_BEARER_TOKEN_BEDROCK`，保留其他
secrets。寫入者只有使用者本人；工具不做 compare-and-swap，也不讀 config history。

本機回復到舊 generation 前，先停用所有已配置的 Bedrock aliases，還原對應的舊 policy 清單：

```sh
review=$("$grok_config" check)
expected_hash=$(printf '%s' "$review" | jq -r .sha256)
"$grok_config" disable --expected-sha256 "$expected_hash"
```

之後由使用者切回原 Claude provider、關閉 Bedrock shell／IDE，再執行記錄的上一代
`/nix/store/...-home-manager-generation/activate`。所有受影響 client 在配對恢復完成後才重開。
`disable` 使用直接失敗的 provider，回復流程不會重新啟用舊 AWS token helper。

本機回復與更新 Doppler 都不會撤銷 AWS key。停用／永久刪除 key 及 IAM 資源另行確認。
全部 staged clients 結束後，清理這次由 `mktemp` 建立的 staging 目錄。

## 歷史紀錄：Claude 2.1.283 來源核對

已核對 [官方 release manifest][release-283] 的
`platforms["darwin-arm64"].checksum`、本機公開執行檔及解包來源，SHA-256 為：

```text
d8cb1e5c79684cc12a8bfc813e3a2073406921b6245744b3009be3ab5651d21e
```

以下模組路徑相對於原生檔案 `__BUN` 內的 `/$bunfs/root/`，行號對應解包後僅做
Prettier 排版的 JavaScript。審查以已核對的 2.1.282 為比較基準。

- **推論認證**：`chunk-hzevqd7x.js:22738–22789` 從 bearer 建立 `Wt`，且
  `an = !Wt && !We && !Zt ? await QK() : null`；其他 credential resolvers 也受
  `!Wt && !We` 限制。`chunk-1jfzd350.js:492–502,571–586` 把 key 傳入
  `authToken: r`，僅在 `if (!this.skipAuth && !this.authToken)` 時做 SigV4。
  啟動時的 AWS helpers 另受 launcher 的 `AUTH_HELPERS` 禁止條件約束。
- **Discovery／counting 認證**：`chunk-1vt3h958.js:649–737` 以
  `if (!r && !a.AWS_BEARER_TOKEN_BEDROCK)` 限制顯式 credentials；
  `chunk-5qj86qz3.js:4098–4111` 選擇 `return ["httpBearerAuth"]`，
  `chunk-71c57f0c.js:107–155,328–336` 解析 bearer identity 並設定 Authorization。
- **模型識別**：`chunk-fqtthcxr.js:61–63` 的
  `return e.replace(/\[(1|2)m\]/gi, "");` 由 `uD` 呼叫。
  `chunk-1vt3h958.js:15103–15108` 對具體 Bedrock ID 提早回傳，
  `chunk-wyjbafrm.js:98154–98175` 使用 `model: uD(h.model)`；
  `chunk-1jfzd350.js:549–565` 以 `let u = n.model` 建立 invoke 路徑。
  CountTokens 的 backing model 由 GetInferenceProfile 回應導出：
  `chunk-1vt3h958.js:759–795` 讀取 `models?.[0]?.modelArn`。實際服務回應仍待驗收。
- **新增來源與政策**：`chunk-cpf7rt77.js:5414–5426` 呼叫 signed-client-data
  loader，再解析初始模型；`chunk-9kx8dy2e.js:190–205` 先以
  `if (Ie() !== "firstParty")` 拒絕第三方 provider。
  `chunk-18sktzq8.js:8091–8100` 將 `availableModelsMatch`／`deniedModels` 限於
  managed settings；`chunk-fr7r2xfj.js:1005–1013` 的 `if (c && !Vr(c))`
  分支可能替換模型。對應入口現由 launcher 停止，交由使用者或管理者協調。
- **子程序環境**：`chunk-8mkwx7mn.js:1045–1060,1427` 將 bearer 與其 `INPUT_`
  形式列入清單；`chunk-hkrvpm2b.js:785–795,1057–1070` 在 scrub 啟用時執行
  `delete x[p]`。`hs()` 的呼叫點包括 shell 與 command hooks
  （`chunk-wyjbafrm.js:41880–41897,105880–105966`）、MCP-stdio
  （`chunk-w61ke47p.js:3087–3110`、`chunk-gg4jhzsm.js:2869–2891`）及 LSP
  （`chunk-wthhr3tb.js:3491–3497`）。
  MCP 的 `_yn → Aj` 預設環境展開另經
  `chunk-wyjbafrm.js:12235–12265` 的 `(B9e().length > 0 && I4n(e))`，再執行
  `let ze = He ? "" : Ne`；名稱判斷見 `chunk-hkrvpm2b.js:895–898` 及
  `chunk-8mkwx7mn.js:1467–1512,1832–1835,1861–1881`。這項結論依賴啟動時明確
  設定 `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`。Overlay 自 2026-12-09 起不再設定它
  （scrub 會強制 permission mode 為 `default`，使 `permissions.defaultMode` 與
  bypass 失效），因此上述清除不再發生：bearer 會傳進 shell、hooks、MCP-stdio 與
  LSP 子程序。

- **CLI 空 MCP 設定**：`chunk-cpf7rt77.js:4257,4625–4685` 將 `mcpConfig` 交給
  `Not`，錯誤時呼叫 `nn`；`chunk-yzbw3nz3.js:14–20` 以 `console.error` 與
  `process.exit(1)` 結束。`chunk-wyjbafrm.js:25559–25587` 實際執行
  `u({ mcpServers: fe(o(), ae()) }).safeParse(n)`。已在隔離 VM 使用同一份 Zod 與
  抽出的 `Not` 重現：`{}` 產生 `mcpServers` 致命錯誤，`{"mcpServers":{}}` 通過。
  驗收器的 CLI 參數已採用通過的格式，並測試固定錯誤分類與秘密字串缺席。

隔離的純函式測試涵蓋四個模型 alias、四個直接 pin 與 `[1m]` 正規化；MCP 展開另以
可辨識及無特殊格式的假 bearer 比較兩版本。這些檢查支援可信任主機上的啟動相容性。
函式型 hooks、任意 plugin／runtime 修改、同使用者檔案與程序存取仍屬信任界線；
真實 discovery／counting、模型請求、context budget 與互動流程依第 3 節另行驗收。

[release-283]: https://downloads.claude.ai/claude-code-releases/2.1.283/manifest.json

## 歷史紀錄：Claude 2.1.284 與 Sonnet 5.5 來源核對

官方 [release manifest][release-284] 的 darwin-arm64 checksum 與本機公開執行檔一致，
大小為 226563088 bytes：

```text
50a14c2f50f56668380fdda490167f1d3630d5cc18fb8aed3073c2c7ea7314fe
```

[官方模型文件][model-config] 明載 Sonnet 5.5 要求 v2.1.284 以上。這份共用配置
採用 Sonnet 5.5；版本下限僅作相容性資訊，不是 launcher 的准入檢查。
以下為當時的來源審查紀錄，不能推論後續版本具有相同行為。

以下路徑相對於 `/$bunfs/root/`，行號對應從原生 `__BUN` 解包後，以 Prettier
3.9.9、babel、printWidth 80 排版的 JavaScript。比較基準為先前核准的 2.1.283。

- **推論認證**：`chunk-9gy1t01w.js:24139–24190` 的
  `sn = !Dt && !Ke && !an ? await x5() : null` 避免 bearer 路徑選用 AWS helpers
  或 provider chain。`chunk-8v0m6q2z.js:490–519,549–588` 將 key 傳入
  `authToken`，並只在 `if (!this.skipAuth && !this.authToken)` 時簽 SigV4。
- **Discovery／counting**：`chunk-f5tnbmwk.js:660–747` 以
  `if (!r && !a.AWS_BEARER_TOKEN_BEDROCK)` 限制顯式 credentials；
  `chunk-0qharv6h.js:4098–4117` 優先選擇 `httpBearerAuth`。
  `chunk-et43s63y.js:24–42` 從 signingName 導出 bearer env key；
  `chunk-vhsp24zz.js:120–155,328–336` 選定 identity 後停止搜尋並建立 Bearer header。
- **模型識別**：`chunk-f5tnbmwk.js:14154–14157,15137–15164` 讓 `sonnet` 使用明確的
  env pin；`:15262–15267` 的 `if (!Object.hasOwn(e1, r)) return n` 保留 global ID。
  `chunk-qb91b6mb.js:62–64` 移除 context suffix，
  `chunk-ra61p37g.js:96944–96972` 以 `model: AD(h.model)` 組裝請求。
  `chunk-8x984w3d.js:295–318` 包含 Sonnet 5.5 與 Bedrock native 1M metadata；
  實際 context budget 仍須驗收。
- **Backing model**：`chunk-f5tnbmwk.js:770–805` 從
  `models?.[0]?.modelArn` 取得 foundation ID，
  `chunk-ra61p37g.js:35920–35940` 將它交給 CountTokens。合成回應測試涵蓋這項轉換；
  服務對該模型的 CountTokens 支援仍須驗收。
- **來源／控制**：設定 schema 的完整 field union 為 189 → 189；新增 static CLI
  registration 僅 marketplace add 的 `--from-link`。
  `chunk-fs3nw7w7.js:190–205` 仍在 signed loader 以
  `Ie() !== "firstParty"` 拒絕第三方 provider。既有 host／SDK／來源變更與 managed
  模型限制仍由 launcher 停止，未放寬這些 guards。
- **子程序環境**：`chunk-e5vhf14c.js:1056–1075,1434–1441` 包含 bearer 與 `INPUT_`
  形式；`chunk-cvnzry36.js:788–798,1063–1078` 在 scrub latch 啟用時執行
  `delete x[p]`。普通 Bash／command hooks 的 `hs()` 使用點位於
  `chunk-ra61p37g.js:41423–41440,104989–105074`；MCP-stdio 位於
  `chunk-1fy6q12v.js:3112–3136`，LSP 位於 `chunk-kdmtx73x.js:3491–3498`。
  LSP 使用 `extendEnv: !1`。MCP 展開的
  `chunk-ra61p37g.js:12042–12077` 使用 `let ze = He ? "" : Ne`，使存在的 bearer
  env reference 成為空值，並避免取回 `${VAR:-default}`。

獨立來源審查與主流程重跑通過 84 項 native core cases、272 項 scrub／MCP cases，
另有 lazy-provider 負向控制與來源邊界檢查。原始 JS records 逐個與 binary byte spans
核對。測試涵蓋抽出來源的 VM／合成案例；machine code 等價性與 live Bedrock 行為
仍待另外驗證。

核准限於既有可信任主機與 standalone macOS 範圍。原核准條件要求
`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`；使用者於 2026-12-09 決定為了 bypass mode 移除它，
子程序取得 bearer 屬已接受的風險。仍須維持空 AWS config／credentials files、helper／source
限制與 DNT 傳遞。明確 child-env literals、function hooks、plugins、shell startup、
同使用者檔案／程序存取與 proxy／TLS 仍屬原信任界線；沒有新增每請求目的地或模型綁定保證。

IAM 部署、候選程式 preflight、Home Manager activation、真實模型與工具往返、
discovery／counting、fallback、1M budget 及背景流程，依上方使用者驗收流程分別確認。

[release-284]: https://downloads.claude.ai/claude-code-releases/2.1.284/manifest.json
[model-config]: https://code.claude.com/docs/en/model-config

## Haiku 5.5 公開來源更新（2026-10-08）

依 [AWS 官方 model card][haiku-55]，foundation ID 為
`anthropic.claude-haiku-5-5`，Global profile 為 `global.anthropic.claude-haiku-5-5`，
支援 Tokyo 入口與原生 1M context，最大輸出 128K。此配置採使用者選定的 Global route；
Grok 新增 alias 的輸出上限維持本次核准的 8192，不提高到服務上限。
AWS 記載 adaptive thinking 預設 medium，支援 low／medium／high／xhigh／max；
本次不改既有 effort preferences，也不另設新 alias 的 effort。
Runtime CountTokens 不支援此模型；驗收須將正常能力限制與認證／IAM 錯誤分開，
不可把 counting 不支援當作通過或放寬模型識別核對。

[Claude model config][model-config] 要求 Haiku 5.5 使用 2.1.293 以上。
本次協調流程已確認 Claude Code 2.1.293、Grok 1.0.46；使用者批准 Marketplace offer
後已完成開通，Tokyo 查詢確認模型 AVAILABLE；後續 IAM 與實測結果分別記錄於下方。
Haiku 4.5 ID 仍可輸出為白名單診斷標籤，但不符合升級後 Haiku caller 的 response identity。

公開來源的合成測試通過：Grok helper／migration 25 項、Claude launcher 95 項、
verifier 39 項，共 159 項且無 skips；Python Ruff lint／format、Nix format 與 Bats
ShellCheck 通過。協調端另執行 `mise run ci:bedrock-api-key`，25 項必要 Bats 全部通過且無 skips。
Nix candidate build 成功，四個修改後的 Python 元件與 generated Haiku overlay 均核對一致。
候選 manifest：`/nix/store/krr71l95wcq3v1pl4ijgkw4n52fyii6d-bedrock-build-manifest.json`。

IAM 已部署為 `UPDATE_COMPLETE`：Claude policy / boundary 為 `v2`，其他 policy 維持
`v1`，完整 document 核對與四份 Access Analyzer validation 通過。
77 組、221 筆資源層級 IAM simulation 通過；詳細紀錄位於 AWS 專案 commit `c9453b4` 的
`infra/README.md`。

候選 preflight 回報 `status=ok`、Haiku 5.5 pin 正確、沒有 credential helpers 或 persisted bearer。
隔離 staging 成功；以維護中的 verifier 各啟動一次新程序，Claude `haiku` 與 Grok
`bedrock-haiku-5.5` 都完成 Read 工具往返並回報 `base-smoke-passed`。
兩者的 `response_model_verified=true`、`model_identity_source=model-id`，回報 context 為 1000000。
`wire_model_id_verified=false`；實際 1M 容量、背景／插件及 warm-cache 等完整整合 gates
仍未因此被驗證，verifier 的 `deployment_ready` 維持 false。

使用者已親自執行 publish / Home Manager switch，啟用 generation 70：
`/nix/store/pyc465jrg947ah94njpfz7rrf9hx4jjv-home-manager-generation`。
Active manifest 與上述測試候選完全相同；provider helper symlink、安裝中的
`claude-bedrock` / `grok-bedrock` 執行檔也都指向測試過的 build。
正式 Grok `bedrock-haiku-5.5` 已核對 Tokyo Messages、`bedrock-doppler`、1M context、
8192 output tokens、anthropic-version header；config mode 為 0600，沒有 inline credentials。
Grok 預設維持 `azure-astra`。Claude overlay 與候選相同，Haiku pin 為 5.5，
預設 `opus[1m]`、fallback `sonnet` 不變；切換後 preflight 回報 `status=ok`。
既有 CLI session 需重新啟動才能載入新設定。

切換前 generation 69 保留作回復參考：
`/nix/store/iq71lw3p60mp50skddd76zcr8dh2zsrz-home-manager-generation`。
先前完整 activation candidate 為
`/nix/store/z0m967426kv6hq6qdw3p82raly35rs60-home-manager-generation`；
除 Bedrock 元件外，已核對的 zsh/profile/font marker 差異只有 Nix store path hash，
本機 Usercommand 內容一致，`nix store diff-closures` 沒有版本或大小差異輸出。
Activation 包含 `sops-nix-sync` 與 `dockerCredentials`，此類正式切換仍由使用者親自執行。

[haiku-55]: https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-haiku-5-5.html
