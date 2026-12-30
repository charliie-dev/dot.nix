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
  此方案沒有每請求的目的地或模型綁定保證：使用者、project 或 local settings 的
  `modelOverrides` 仍可把 alias 導到其他模型，只有 AWS IAM 會擋。無到期日的 key 依賴主動撤銷。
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
`check`、`stage`、`publish` 與 `disable` 都要求設定已含五個 aliases
（`bedrock-grok`、`bedrock-fable`、`bedrock-opus`、`bedrock-sonnet`、`bedrock-haiku`），
缺少任一個（包括仍用帶版本的舊名稱）就會停止，不會代為新增：`bedrock-grok-config` 回報
`configuration-operation-failed`，`grok-bedrock` 回報 `grok-configuration-preflight-failed`。各 alias 的 model ID
須完整符合其系列的 `global.*` 形式（版本不寫死，准入版本由 AWS IAM 決定），
並使用 Tokyo endpoint 與對應 backend；四個 Claude alias 還要在 `extra_headers` 設定
`anthropic-version = "2023-06-01"`；既有 alias 的自訂欄位保留，routing／認證衝突
仍會停止。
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
launcher 不強制版本下限。
區域與 overlay env 只在 `runtime.nix` 定義一次；Nix 同時寫出
overlay 與 `runtime.json`，`claude.py` 從 `runtime.json` 讀取，不另存一份。
Claude 只固定 Haiku 的版本，寫在 `runtime.nix` 的 `ANTHROPIC_DEFAULT_HAIKU_MODEL`：產生標題這類
背景工作會用它，沒有設定時會改用 session 的主模型與費率。其他系列不固定：overlay 把
`ANTHROPIC_DEFAULT_{FABLE,OPUS,SONNET}_MODEL` 與四個 `_MODEL_NAME` 設為空字串（同時蓋掉使用者
settings `env` 裡的同名變數，shell 內的同名變數也會被 launcher 移除），並設定 `ANTHROPIC_BEDROCK_REGION_PREFIX=global`。Client 因此對
這些 alias 使用自己內建的預設版本，優先走 `global.*` profile；帳號沒有列出該 profile 時會改用
其他 prefix。允許哪些版本由 AWS IAM 決定。
內建預設不一定是最新版；要用較新的版本就以 `--model` 指定完整 ID。
預設模型被 IAM 拒絕，或請求被安全分類器攔下時，client 會改用較舊的 Opus 等其他版本或 `sonnet`
fallback 繼續執行，`-p` 仍以 0 結束；exit code 不能證明用的是指定的模型，要看回報的 model ID
（驗收器列在 `reported_models`）。
較新的版本可能有不同的資料保留條款；在 IAM 開放前先確認，開放後預設 alias 會自動改用它。
`--model` 接受 `fable`、`opus`、`sonnet`、`haiku`、`fable[1m]`、`opus[1m]`，或完整的
`global.anthropic.claude-<fable|opus|sonnet|haiku>-<version>`；`--fallback-model` 接受
`sonnet` 或完整的 Sonnet ID。Opus 預設與 Sonnet fallback 不變。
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
其他名稱顯示為 `unrecognized`；alias 與完整符合已知系列形式的 ID 可原樣顯示。
Grok 可回報本次請求的白名單設定鍵；driver 只接受該鍵與預期的 model ID，沿用單一
`[1m]` 顯示後綴正規化。預期的 ID 在 Claude 路徑是該系列的 `global.anthropic.*` 形式；
在 Grok 路徑是 staging 設定中的實際 ID，取不到時用同一系列形式。其他設定鍵、他系列的
ID 與未知模型仍須拒絕。Claude 路徑繼續要求可核對的 model ID。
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
  --inference-profile-identifier <model-id> \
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

Publisher 更新五個 provider 引用、新 provider table、有序 shell policy，並將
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
grok-bedrock --model bedrock-haiku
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

若舊 generation 的 Grok alias 名稱帶版本，執行 `disable` 後要先把設定裡的 alias 名稱與
model ID 都改回該 generation 的值，否則舊工具會停止。

之後由使用者切回原 Claude provider、關閉 Bedrock shell／IDE，再執行記錄的上一代
`/nix/store/...-home-manager-generation/activate`。所有受影響 client 在配對恢復完成後才重開。
`disable` 使用直接失敗的 provider，回復流程不會重新啟用舊 AWS token helper。

本機回復與更新 Doppler 都不會撤銷 AWS key。停用／永久刪除 key 及 IAM 資源另行確認。
全部 staged clients 結束後，清理這次由 `mktemp` 建立的 staging 目錄。
