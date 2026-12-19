{
  config,
  pkgs,
  lib,
  enableSecrets ? false,
  ...
}:
let
  dopplerDir = "${config.xdg.dataHome}/doppler";
  dopplerTokenPath = "${dopplerDir}/token";
  # fetch 與目標命令共用的隔離 config 目錄:fetch 走 --config-dir flag,目標命令
  # 走 DOPPLER_CONFIG_DIR。兩者都不指定的話 doppler 會落回 ~/.doppler 在家目錄建
  # config;指到 XDG config 又會讓目標命令拿到那裡的 login token。
  dopplerRunConfigDir = "${config.xdg.cacheHome}/doppler-run";
  # profile → 要注入的 secret 名字。fetch 的 --only-secrets、Codex 的 exclude 與
  # 下面的 assertions 都從這裡取。
  profiles = {
    azure-grok = [ "AZURE_OPENAI_API_KEY" ];
    azure-codex = [ "AZURE_OPENAI_API_KEY" ];
    azure-pi = [
      "AZURE_OPENAI_API_KEY"
      "AZURE_OPENAI_BASE_URL"
      "AZURE_OPENAI_DEPLOYMENT_NAME_MAP"
    ];
    claude-oauth = [ "CLAUDE_CODE_OAUTH_TOKEN" ];
    cloudflare-charliie = [ "CF_TOKEN_CHARLIIE_RO" ];
    cloudflare-anmo = [ "CF_TOKEN_ANMO_RO" ];
  }
  // lib.optionalAttrs enableSecrets {
    bedrock-grok-token = [ "AWS_BEARER_TOKEN_BEDROCK" ];
    bedrock-claude = [ "AWS_BEARER_TOKEN_BEDROCK" ];
  };
  unixCoreEnvironmentNames = [
    "PATH"
    "SHELL"
    "TMPDIR"
    "TEMP"
    "TMP"
    "HOME"
    "LANG"
    "LC_ALL"
    "LC_CTYPE"
    "LOGNAME"
    "USER"
  ];
  agentShellEnvironmentNames = unixCoreEnvironmentNames;
  # grok 的 shell tool 額外放行 TYPESAFE_API_KEY(sops 解密、.zshenv 常駐的 key,
  # 見 modules/secrets/sops.nix)。codex-azure 維持 agentShellEnvironmentNames。
  grokShellEnvironmentNames = unixCoreEnvironmentNames ++ [ "TYPESAFE_API_KEY" ];
  baseSensitiveNames = [
    "DOPPLER_TOKEN"
    "DOPPLER_PROJECT"
    "DOPPLER_CONFIG"
    "DOPPLER_ENVIRONMENT"
    "AZURE_OPENAI_API_KEY"
    "AZURE_OPENAI_BASE_URL"
    "AZURE_OPENAI_DEPLOYMENT_NAME_MAP"
    "AZURE_OPENAI_API_ENDPOINT"
    "TSTRUCT_TOKEN"
    "CLAUDE_CODE_OAUTH_TOKEN"
    "CF_TOKEN_CHARLIIE_RO"
    "CF_TOKEN_ANMO_RO"
    "CF_API_TOKEN"
    "CLOUDFLARE_API_TOKEN"
    "CF_ACCOUNT_ID"
    "CLOUDFLARE_ACCOUNT_ID"
    "CF_ZONE_ID"
    "CF_ZONE_NAME"
  ];
  sensitiveNames = baseSensitiveNames ++ lib.optional enableSecrets "AWS_BEARER_TOKEN_BEDROCK";
  grokShellPolicy = {
    "inherit" = "all";
    ignore_default_excludes = true;
    exclude = sensitiveNames;
    include_only = grokShellEnvironmentNames;
  };
  grokPolicySource = pkgs.writeText "bedrock-grok-policy.py" (
    builtins.readFile ../../conf.d/bedrock-api-key/grok_policy.py
  );
  bedrockRuntime = import ../../conf.d/bedrock-api-key/runtime.nix {
    inherit
      config
      pkgs
      lib
      dopplerRun
      sensitiveNames
      grokShellPolicy
      grokPolicySource
      ;
  };
  dopplerRun = pkgs.writeShellApplication {
    name = "doppler-run";
    runtimeInputs = [ pkgs.python3 ];
    text = ''
      # -I:呼叫者的 PYTHONPATH 可以 shadow 掉 stdlib(放一個 re.py 就行)。清理
      # 環境只能決定子行程,這個解譯器本身是在呼叫者的環境下啟動的。
      exec python3 -I ${pkgs.writeText "doppler-run.py" ''
        import json
        import os
        import re
        import runpy
        import subprocess
        import sys
        from urllib.parse import urlsplit

        DOPPLER = "${pkgs.doppler}/bin/doppler"
        API_HOST = "https://api.doppler.com"
        PROJECT = "dot-nix"
        CONFIG = "dev_personal"
        HOME = ${builtins.toJSON config.home.homeDirectory}
        TOKEN_PATH = ${builtins.toJSON dopplerTokenPath}
        RUN_CONFIG_DIR = ${builtins.toJSON dopplerRunConfigDir}
        GROK_CONFIG = ${builtins.toJSON "${config.xdg.configHome}/grok/config.toml"}
        GROK_HOME = ${builtins.toJSON "${config.xdg.configHome}/grok"}
        CODEX_HOME = ${builtins.toJSON "${config.xdg.configHome}/codex"}
        GROK_POLICY = runpy.run_path(${builtins.toJSON (toString grokPolicySource)})
        GROK_SHELL_POLICY = json.loads(${builtins.toJSON (builtins.toJSON grokShellPolicy)})
        SENSITIVE = set(${builtins.toJSON sensitiveNames})
        PROFILES = json.loads(${builtins.toJSON (builtins.toJSON profiles)})
        CF = {
            "cloudflare-charliie": (
                "CF_TOKEN_CHARLIIE_RO",
                "864dd04341d2aca5804853428630fbc4",  # betterleaks:allow account ID, not a secret
                "81b636594b5278a3f8c9d7e386b71f3c",
                "charliie.dev",
            ),
            "cloudflare-anmo": (
                "CF_TOKEN_ANMO_RO",
                "8970faafb1d450c722678d598a626820",  # betterleaks:allow account ID, not a secret
                "3013ec25b311952bdab9e8284c6ca79a",
                "anmo.tw",
            ),
        }
        CF_TOKEN_RE = re.compile(r"^[0-9A-Za-z_-]{40,80}$")
        FETCH_TIMEOUT = 120
        # doppler run 的子行程只把自己的環境以 JSON 寫回 pipe。
        PRINTER = "import json, os, sys; json.dump(dict(os.environ), sys.stdout)"

        def fail(message):
            print(f"doppler-run: {message}", file=sys.stderr)
            raise SystemExit(1)

        def read_token():
            # sandbox 寫不到 ~/.local/share/doppler 與 ~/.config/sops-nix,
            # 一般 open 即可。
            try:
                with open(TOKEN_PATH, "rb") as handle:
                    token = handle.read(65537).decode("utf-8")
            except (OSError, UnicodeDecodeError):
                fail("token file is unavailable")
            if not token or len(token) > 65536 or any(c in token for c in "\x00\r\n"):
                fail("token file has an invalid encoding")
            return token

        def ensure_run_config_dir():
            # 目標命令與 fetch 同 uid,可以把選項寫進這個 config file 影響下一次
            # fetch;每次執行前清掉。O_NOFOLLOW + dir_fd:sandbox 寫得到
            # ~/.cache,若把 doppler-run 換成指向 ~/.doppler 的 symlink,跟隨
            # 下去就會刪掉使用者的 doppler login,所以 symlink 一律拒絕。
            try:
                os.makedirs(RUN_CONFIG_DIR, mode=0o700, exist_ok=True)
                fd = os.open(RUN_CONFIG_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            except OSError:
                fail("isolated config directory is unavailable or a symlink")
            try:
                os.unlink(".doppler.yaml", dir_fd=fd)
            except FileNotFoundError:
                pass
            except OSError:
                fail("isolated config file cannot be reset")
            finally:
                os.close(fd)

        def validate_grok_policy():
            # read_config 自己做 O_NOFOLLOW + fstat 的型別與 owner 檢查。
            try:
                document, _ = GROK_POLICY["read_config"](GROK_CONFIG)
                GROK_POLICY["validate_shell_policy"](document, GROK_SHELL_POLICY)
            except ValueError:
                fail("Grok shell environment policy has drifted")

        def clean_environment(source):
            # 前綴清除:doppler 有 40 幾個可經 DOPPLER_* 覆寫的全域選項,逐一列舉
            # 遲早漏掉。不在 profile 裡的 secret 名字也不會被帶進目標命令。
            return {
                k: v
                for k, v in source.items()
                if k not in SENSITIVE and not k.startswith("DOPPLER_")
            }

        def fetch_argv(profile):
            # 來源全部走 flag:doppler 的優先序是 flag > env > config file
            # (doppler-run.bats 對 pinned binary 驗證)。--no-verify-tls=false
            # 讓 cobra 的 Changed 為真,config file 與 DOPPLER_VERIFY_TLS 都蓋不
            # 過;--api-host 擋 planted .doppler.yaml 與 DOPPLER_API_HOST 把 token
            # 送去別處。--no-check-version 擋版本檢查的網路呼叫。
            argv = [
                DOPPLER, "run", "--no-fallback",
                "--no-verify-tls=false", "--no-check-version",
                "--api-host", API_HOST,
                "--config-dir", RUN_CONFIG_DIR,
                "--project", PROJECT, "--config", CONFIG,
            ]
            for name in PROFILES[profile]:
                argv.extend(("--only-secrets", name))
            return [*argv, "--", sys.executable, "-I", "-c", PRINTER]

        def fetch_environment(token):
            # 白名單而非清除名單:Go 的 net/http 認 *_PROXY,SSL_CERT_* 會取代
            # 信任錨,GODEBUG=x509sslcertoverrideplatform=1 讓 darwin 也改從
            # SSL_CERT_FILE 載入(這個 binary 內建的預設是 0),再加上 DOPPLER_*
            # 覆寫;逐一列舉遲早漏掉。doppler 沒有 HOME 會直接失敗,PATH 用不到
            # (子行程是絕對路徑)但固定住。
            return {"HOME": HOME, "PATH": "/usr/bin:/bin", "DOPPLER_TOKEN": token}

        def fetch(profile, token):
            # 短命子行程取 secrets 經 pipe 交回:doppler 結束後才 exec 目標命令,
            # 帶 DOPPLER_TOKEN 的行程不會留在目標命令的祖先鏈上(同 uid 讀得到
            # 祖先的初始環境,KERN_PROCARGS2 或 /proc/<pid>/environ)。
            try:
                result = subprocess.run(
                    fetch_argv(profile), env=fetch_environment(token),
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    timeout=FETCH_TIMEOUT, check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                fail("Doppler fetch did not complete")
            if result.returncode != 0:
                fail("Doppler fetch failed")
            try:
                secrets = json.loads(result.stdout)
            except ValueError:
                secrets = None
            if not isinstance(secrets, dict):
                fail("Doppler fetch returned malformed data")
            return secrets

        def validate_pi(env):
            parsed = urlsplit(env["AZURE_OPENAI_BASE_URL"])
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                fail("Azure base URL failed validation")
            seen = set()
            entries = env["AZURE_OPENAI_DEPLOYMENT_NAME_MAP"].split(",")
            if not entries:
                fail("Azure deployment map failed validation")
            for entry in entries:
                if entry.count("=") != 1:
                    fail("Azure deployment map failed validation")
                model, deployment = (part.strip() for part in entry.split("=", 1))
                if (
                    not model
                    or not deployment
                    or model in seen
                    or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7f for ch in model + deployment)
                ):
                    fail("Azure deployment map failed validation")
                seen.add(model)

        def launch(profile, command, secrets):
            # DOPPLER_PROJECT / DOPPLER_CONFIG 來自 API 回應而不是 flag,
            # 擋的是發給別的 config 的 token。
            if secrets.get("DOPPLER_PROJECT") != PROJECT or secrets.get("DOPPLER_CONFIG") != CONFIG:
                fail("Doppler source metadata does not match the pinned project and config")
            final = clean_environment(os.environ)
            if profile == "azure-grok":
                final.pop("GROK_CONFIG", None)
                final.pop("GROK_CONFIG_PATH", None)
                final["GROK_HOME"] = GROK_HOME
            if profile == "azure-codex":
                final["CODEX_HOME"] = CODEX_HOME
            final["DOPPLER_CONFIG_DIR"] = RUN_CONFIG_DIR
            for name in PROFILES[profile]:
                value = secrets.get(name)
                if not isinstance(value, str) or not value or any(c in value for c in "\x00\r\n"):
                    fail("injected profile data failed validation")
                final[name] = value
            if profile == "azure-pi":
                validate_pi(final)
            if profile in CF:
                source, account, zone, zone_name = CF[profile]
                token = final.pop(source)
                if not CF_TOKEN_RE.fullmatch(token):
                    fail("Cloudflare token failed validation")
                final.update({
                    "CF_API_TOKEN": token,
                    "CLOUDFLARE_API_TOKEN": token,
                    "CF_ACCOUNT_ID": account,
                    "CLOUDFLARE_ACCOUNT_ID": account,
                    "CF_ZONE_ID": zone,
                    "CF_ZONE_NAME": zone_name,
                })
            os.execvpe(command[0], command, final)

        def main():
            if len(sys.argv) < 4 or sys.argv[2] != "--" or sys.argv[1] not in PROFILES:
                fail("usage: doppler-run <fixed-profile> -- <command> [args...]")
            profile, command = sys.argv[1], sys.argv[3:]
            if profile == "azure-grok":
                validate_grok_policy()
            token = read_token()
            ensure_run_config_dir()
            launch(profile, command, fetch(profile, token))

        if __name__ == "__main__":
            try:
                main()
            except KeyboardInterrupt:
                raise SystemExit(130) from None
      ''} "$@"
    '';
  };
  wrapper =
    name: profile: command: extraArgs:
    pkgs.writeShellApplication {
      inherit name;
      text = ''
        exec ${dopplerRun}/bin/doppler-run ${profile} -- ${command} ${extraArgs} "$@"
      '';
    };
  codexAzure = pkgs.writeShellApplication {
    name = "codex-azure";
    text = ''
      for arg in "$@"; do
        case "$arg" in
          -c | -c?* | --config | --config=* | -p | -p?* | --profile | --profile=* | --enable | --enable=* | --disable | --disable=*)
            echo "codex-azure: caller configuration overrides are not allowed" >&2
            exit 2
            ;;
        esac
      done
      exec ${dopplerRun}/bin/doppler-run azure-codex -- codex \
        --disable hooks \
        --disable shell_snapshot \
        -c 'notify=[]' \
        -c 'shell_environment_policy.inherit="all"' \
        -c 'shell_environment_policy.include_only=${builtins.toJSON agentShellEnvironmentNames}' \
        -c 'shell_environment_policy.ignore_default_excludes=false' \
        -c 'shell_environment_policy.exclude=${builtins.toJSON profiles.azure-codex}' \
        "$@"
    '';
  };
in
lib.mkMerge [
  {
    # 這些清單的關係在 eval 時檢查;homeConfigurations 的 activationPackage 會失敗。
    assertions = [
      {
        assertion = lib.intersectLists sensitiveNames grokShellEnvironmentNames == [ ];
        message = "doppler-run: Grok include_only must not pass a sensitive name";
      }
      {
        assertion = lib.all (name: lib.elem name sensitiveNames) (
          lib.concatLists (lib.attrValues profiles)
        );
        message = "doppler-run: every injected profile secret must be on the sensitive list";
      }
      {
        assertion = lib.all (names: lib.unique names == names) [
          sensitiveNames
          grokShellEnvironmentNames
        ];
        message = "doppler-run: Grok shell policy lists must not repeat a name";
      }
    ];
    home.activation.dopplerLegacyCleanup = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
            legacy=${lib.escapeShellArg "${dopplerDir}/env"}
            if [ -e "$legacy" ] || [ -L "$legacy" ]; then
              ${pkgs.python3}/bin/python3 - "$legacy" <<'PY'
      import os, stat, sys
      path = sys.argv[1]
      st = os.lstat(path)
      if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
          raise SystemExit("doppler legacy cleanup: unsafe file type")
      if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o600:
          raise SystemExit("doppler legacy cleanup: unsafe owner or mode")
      PY
              $DRY_RUN_CMD rm -- "$legacy"
            fi
    '';
  }
  (lib.mkIf enableSecrets {
    home.packages = [
      pkgs.doppler
      dopplerRun
      (wrapper "grok-azure" "azure-grok" "grok" "")
      (wrapper "pi-azure" "azure-pi" "pi" "")
      (wrapper "claude-oauth" "claude-oauth" "claude" "")
      codexAzure
    ]
    ++ bedrockRuntime.packages;
    xdg.configFile = bedrockRuntime.files;
  })
]
