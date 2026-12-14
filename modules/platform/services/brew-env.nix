# Darwin brew-env — 登入時把 code-agent 的 *_HOME、bun/npm/terraform 的 XDG 路徑
# 與 grok 隱私釘子設為 launchd
# 全域環境變數(gui domain),讓「非經 shell 啟動」的程式也解析到 XDG 路徑:
#   - GUI app:ChatGPT.app 內建的 codex(讀 CODEX_HOME)
#   - Dock/Finder/launchd 啟動的任何 brew cask / CLI
# shell 啟動的 CLI 已由 home.sessionVariables 覆蓋;此 agent 補上 GUI 那一段。
#
# 注意:launchctl setenv 只對「之後啟動」的程式生效 → 已開著的 app 需重啟才吃到。
# 用 nix 插值展開絕對路徑,因為 launchd 環境沒有 $XDG_* 變數。
# 未來其他 brew 工具要走 XDG 也往這裡加 setenv 即可。
#
# DOPPLER_CONFIG_DIR 是唯一的例外,不取 sessionVariables 的值。doppler 沒有
# GUI app,只有 CLI 與 TUI(doppler tui),兩者都從 shell 啟動、吃 shell 端的
# ~/.config/doppler,所以這裡設的值在日常操作中根本讀不到 —— 只有「GUI 啟動
# 且不經 shell 的東西直接呼叫 doppler」才會碰到,例如 Raycast/Alfred 的 script
# command。那種情況指向空目錄,行為與改動前(落回 ~/.doppler)等價,差別是不在
# 家目錄留 dotfile,而且不會把 shell 端目錄裡的 / scope login token 一起交出去。
{
  config,
  pkgs,
  lib,
  ...
}:
let
  env = config.home.sessionVariables;
  # gui domain 專用的空 config 目錄,不是 shell 端的 ${env.DOPPLER_CONFIG_DIR}。
  dopplerGuiConfigDir = "${config.xdg.cacheHome}/doppler-gui";
  # A named script rather than an inline `/bin/sh -c` body, so the process keeps
  # the agent's name instead of turning back into "sh" after exec.
  setenvText = ''
    /bin/launchctl setenv CLAUDE_CONFIG_DIR "${env.CLAUDE_CONFIG_DIR}"
    /bin/launchctl setenv CODEX_HOME "${env.CODEX_HOME}"
    /bin/launchctl setenv COPILOT_HOME "${env.COPILOT_HOME}"
    /bin/launchctl setenv GROK_HOME "${env.GROK_HOME}"
    /bin/launchctl setenv MCP_REMOTE_CONFIG_DIR "${env.MCP_REMOTE_CONFIG_DIR}"
    # 不經 zsh 的行程(launchd agent、GUI app 叫起的 bash -c)讀不到
    # hm-session-vars,會落回 ~/.bun、~/.npm、~/.terraform.d。
    /bin/launchctl setenv BUN_INSTALL "${env.BUN_INSTALL}"
    /bin/launchctl setenv BUN_INSTALL_CACHE_DIR "${env.BUN_INSTALL_CACHE_DIR}"
    /bin/launchctl setenv NPM_CONFIG_USERCONFIG "${env.NPM_CONFIG_USERCONFIG}"
    /bin/launchctl setenv TF_CLI_CONFIG_FILE "${env.TF_CLI_CONFIG_FILE}"
    # brew 版 doppler CLI,作用面見檔案開頭的例外說明。不用 shell 端的值是因為
    # 那個目錄的 / scope 帶 login token,設進 gui domain 等於把整個專案的憑證
    # 發給每個 GUI 啟動的行程。
    # Claude Code 的 sandbox 允許寫 ~/.cache,所以 sandbox 裡的 agent 可以把這裡
    # 換成指向 ~/.config/doppler 的 symlink,或放一份改 api-host 的 .doppler.yaml。
    # mkdir -p 兩者都會放行,所以先移掉 symlink、再清掉 config 才 setenv。
    # 建不出目錄就不設,doppler 落回 ~/.doppler。
    dopplerGui=${lib.escapeShellArg dopplerGuiConfigDir}
    [ -L "$dopplerGui" ] && /bin/rm -f "$dopplerGui"
    if /bin/mkdir -p "$dopplerGui" && /bin/chmod 700 "$dopplerGui"; then
      /bin/rm -f "$dopplerGui/.doppler.yaml"
      /bin/launchctl setenv DOPPLER_CONFIG_DIR "$dopplerGui"
    fi
    /bin/launchctl setenv GROK_TELEMETRY_ENABLED "${env.GROK_TELEMETRY_ENABLED}"
    /bin/launchctl setenv GROK_FEEDBACK_ENABLED "${env.GROK_FEEDBACK_ENABLED}"
    /bin/launchctl setenv GROK_TELEMETRY_TRACE_UPLOAD "${env.GROK_TELEMETRY_TRACE_UPLOAD}"
    /bin/launchctl setenv GROK_TELEMETRY_MIXPANEL_ENABLED "${env.GROK_TELEMETRY_MIXPANEL_ENABLED}"
    /bin/launchctl setenv GROK_WORKSPACE_DATA_COLLECTION_DISABLED "${env.GROK_WORKSPACE_DATA_COLLECTION_DISABLED}"
    /bin/launchctl setenv GROK_STORAGE_MODE "${env.GROK_STORAGE_MODE}"
    /bin/launchctl setenv GROK_DISABLE_AUTOUPDATER "${env.GROK_DISABLE_AUTOUPDATER}"
    /bin/launchctl setenv COPILOT_AUTO_UPDATE "${env.COPILOT_AUTO_UPDATE}"
    /bin/launchctl setenv HOMEBREW_NO_ANALYTICS "${env.HOMEBREW_NO_ANALYTICS}"
    /bin/launchctl setenv HOMEBREW_NO_ENV_HINTS "${env.HOMEBREW_NO_ENV_HINTS}"
  '';
  setenv = pkgs.writeShellScript "brew-env" setenvText;
  shellDopplerConfigDir = env.DOPPLER_CONFIG_DIR or "${config.xdg.configHome}/doppler";
in
lib.mkIf pkgs.stdenv.hostPlatform.isDarwin {
  assertions = [
    {
      assertion = !lib.hasInfix shellDopplerConfigDir setenvText;
      message = "brew-env must not publish the shell Doppler config dir (${shellDopplerConfigDir}) to the gui domain; it holds the login token";
    }
  ];

  launchd.agents.brew-env = {
    enable = true;
    # Show up as "brew-env" instead of "sh" in Login Items & Extensions. The agent
    # runs in the `gui` domain (HM default), which starts after GUI login, so the
    # Nix Store volume is already mounted and /bin/wait4path buys nothing.
    waitForNixStore = false;
    config = {
      ProgramArguments = [ "${setenv}" ];
      RunAtLoad = true;
    };
  };
}
