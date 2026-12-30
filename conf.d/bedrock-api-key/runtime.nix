{
  config,
  pkgs,
  lib,
  dopplerRun,
  sensitiveNames,
  grokShellPolicy,
  grokPolicySource,
}:
let
  python = pkgs.python3.withPackages (p: [ p.tomlkit ]);
  grokScript = pkgs.writeText "bedrock-grok.py" (builtins.readFile ./grok.py);
  claudeScript = pkgs.writeText "bedrock-claude.py" (builtins.readFile ./claude.py);
  keyAdminScript = pkgs.writeText "bedrock-key-admin.py" (builtins.readFile ./key_admin.py);
  configScript = pkgs.writeText "bedrock-grok-config.py" (builtins.readFile ./grok_config.py);
  verifyScript = pkgs.writeText "bedrock-verify.py" (builtins.readFile ./verify.py);
  processControl = pkgs.writeText "bedrock-process-control.py" (
    builtins.readFile ./process_control.py
  );
  emptyConfig = pkgs.writeText "bedrock-empty-aws-config" "";
  emptyCredentials = pkgs.writeText "bedrock-empty-aws-credentials" "";
  # Single source for the Claude overlay: claude.py reads region and the
  # whole env from runtime.json instead of keeping its own copy.
  region = "ap-northeast-1";
  # --settings outranks user, project and local settings, so an empty value here
  # neutralises the same key from any of them (managed settings still win; claude.py
  # stops when a managed source sets env, a URL, a proxy or an auth helper). Checked
  # on 2.1.346: empty helpers are accepted by the settings schema and keep a user
  # awsAuthRefresh / awsCredentialExport / apiKeyHelper from running.
  neutralisedEnv = [
    "CLAUDE_CODE_USE_VERTEX"
    "CLAUDE_CODE_USE_FOUNDRY"
    "CLAUDE_CODE_USE_MANTLE"
    "CLAUDE_CODE_USE_ANTHROPIC_AWS"
    "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD"
    "CLAUDE_CODE_USE_GATEWAY"
    "AWS_ACCESS_KEY_ID"
    "AWS_SECRET_ACCESS_KEY"
    "AWS_SESSION_TOKEN"
    "AWS_SECURITY_TOKEN"
    "AWS_PROFILE"
    "AWS_ENDPOINT_URL"
    "AWS_ENDPOINT_URL_BEDROCK"
    "AWS_ENDPOINT_URL_BEDROCK_RUNTIME"
    "ANTHROPIC_BASE_URL"
    "ANTHROPIC_BEDROCK_BASE_URL"
    "ANTHROPIC_FOUNDRY_BASE_URL"
    "ANTHROPIC_FOUNDRY_RESOURCE"
    "ANTHROPIC_VERTEX_BASE_URL"
    "ANTHROPIC_VERTEX_PROJECT_ID"
    "CLOUD_ML_REGION"
    "ANTHROPIC_FOUNDRY_API_KEY"
    "ANTHROPIC_FOUNDRY_AUTH_TOKEN"
    "ANTHROPIC_API_KEY"
    "ANTHROPIC_AUTH_TOKEN"
    "ANTHROPIC_AWS_API_KEY"
    "ANTHROPIC_CUSTOM_HEADERS"
    # Empty so the client uses its own default model per alias instead of a pin from a
    # user's settings env; which versions may run is decided in IAM.
    "ANTHROPIC_DEFAULT_FABLE_MODEL"
    "ANTHROPIC_DEFAULT_OPUS_MODEL"
    "ANTHROPIC_DEFAULT_SONNET_MODEL"
    "ANTHROPIC_DEFAULT_FABLE_MODEL_NAME"
    "ANTHROPIC_DEFAULT_OPUS_MODEL_NAME"
    "ANTHROPIC_DEFAULT_SONNET_MODEL_NAME"
    "ANTHROPIC_DEFAULT_HAIKU_MODEL_NAME"
    "CLAUDE_CODE_OAUTH_TOKEN"
    "GOOGLE_APPLICATION_CREDENTIALS"
  ];
  authHelpers = [
    "apiKeyHelper"
    "awsAuthRefresh"
    "awsCredentialExport"
  ];
  claudeEnv = {
    CLAUDE_CODE_USE_BEDROCK = "1";
    AWS_REGION = region;
    AWS_DEFAULT_REGION = region;
    AWS_CONFIG_FILE = toString emptyConfig;
    AWS_SHARED_CREDENTIALS_FILE = toString emptyCredentials;
    AWS_EC2_METADATA_DISABLED = "true";
    ANTHROPIC_BEDROCK_REGION_PREFIX = "global";
    # The only pinned version: without it background requests such as session titles go to
    # the session's main model, and the client's own Haiku default on Bedrock is older.
    # Needs Claude Code 2.1.293 or later.
    ANTHROPIC_DEFAULT_HAIKU_MODEL = "global.anthropic.claude-haiku-5-5";
  }
  // lib.genAttrs neutralisedEnv (_: "");
  claudeSettings = {
    model = "opus";
    fallbackModel = [ "sonnet" ];
    env = claudeEnv;
  }
  // lib.genAttrs authHelpers (_: "");
  # The bearer only ever arrives through the launcher's process env; a settings
  # entry, even an empty one, would override it.
  credentialLike = name: builtins.match ".*(BEARER|TOKEN|SECRET|API_KEY|ACCESS_KEY).*" name != null;
  overlayChecks =
    lib.assertMsg (lib.all (name: claudeEnv.${name} or null == "") [
      "AWS_PROFILE"
      "AWS_ENDPOINT_URL"
      "AWS_ENDPOINT_URL_BEDROCK"
      "AWS_ENDPOINT_URL_BEDROCK_RUNTIME"
      "ANTHROPIC_BASE_URL"
      "ANTHROPIC_BEDROCK_BASE_URL"
    ]) "bedrock overlay: endpoint and profile keys must be neutralised with empty values"
    && lib.assertMsg (lib.all (name: claudeEnv."ANTHROPIC_DEFAULT_${name}" or null == "") [
      "FABLE_MODEL"
      "OPUS_MODEL"
      "SONNET_MODEL"
      "FABLE_MODEL_NAME"
      "OPUS_MODEL_NAME"
      "SONNET_MODEL_NAME"
      "HAIKU_MODEL_NAME"
    ]) "bedrock overlay: model pins must be neutralised with empty values"
    && lib.assertMsg (lib.hasPrefix "global.anthropic.claude-haiku-" (
      claudeEnv.ANTHROPIC_DEFAULT_HAIKU_MODEL or ""
    )) "bedrock overlay: background work needs a global Haiku model"
    && lib.assertMsg (
      claudeEnv.ANTHROPIC_BEDROCK_REGION_PREFIX or null == "global"
    ) "bedrock overlay: the client must prefer global inference profiles"
    && lib.assertMsg (lib.all (name: claudeSettings.${name} or null == "") [
      "apiKeyHelper"
      "awsAuthRefresh"
      "awsCredentialExport"
    ]) "bedrock overlay: auth helpers must be neutralised with empty values"
    && lib.assertMsg (lib.all (name: builtins.match ".*BEARER.*" name == null) (
      lib.attrNames claudeEnv
    )) "bedrock overlay: no bearer entry, not even an empty one"
    && lib.assertMsg (lib.all (name: !(credentialLike name) || claudeEnv.${name} == "") (
      lib.attrNames claudeEnv
    )) "bedrock overlay: credential-like entries must be empty";
  claudeOverlay = pkgs.writeText "claude-bedrock-settings.json" (builtins.toJSON claudeSettings);
  runtimeData = {
    home = config.home.homeDirectory;
    grok_home = "${config.xdg.configHome}/grok";
    claude_home = "${config.xdg.configHome}/claude";
    grok_policy = toString grokPolicySource;
    process_control = toString processControl;
    doppler_run = "${dopplerRun}/bin/doppler-run";
    doppler_binary = "${pkgs.doppler}/bin/doppler";
    python = "${python}/bin/python3";
    helper_path = "${lib.makeBinPath [ pkgs.coreutils ]}:/usr/bin:/bin";
    grok_binary = "grok";
    claude_binary = "claude";
    claude_overlay = toString claudeOverlay;
    claude_env = claudeEnv;
    empty_aws_config = toString emptyConfig;
    empty_aws_credentials = toString emptyCredentials;
    false_binary = "/usr/bin/false";
    sensitive_names = sensitiveNames;
    shell_policy = grokShellPolicy;
    project = "dot-nix";
    doppler_config = "dev_personal";
    api_host = "https://api.doppler.com";
  };
  runtime = pkgs.writeText "bedrock-runtime.json" (builtins.toJSON runtimeData);
  command =
    name: script: arguments:
    pkgs.writeShellApplication {
      inherit name;
      text = ''
        exec ${python}/bin/python3 -I ${script} ${runtime} ${arguments} "$@"
      '';
    };
  keyHelper = command "bedrock-api-key" grokScript "key";
  grokLauncher = command "grok-bedrock" grokScript "launch";
  claudeLauncher = command "claude-bedrock" claudeScript "";
  keyAdminRuntime = pkgs.writeText "bedrock-key-admin-runtime.json" (
    builtins.toJSON {
      inherit (runtimeData)
        doppler_binary
        project
        doppler_config
        api_host
        ;
      # Candidate check before a write: one ListInferenceProfiles call, which every
      # Bedrock policy grants on Resource "*", over pinned curl and CA bundle.
      curl_binary = "${pkgs.curl}/bin/curl";
      ca_bundle = "${pkgs.cacert}/etc/ssl/certs/ca-bundle.crt";
      bedrock_probe_url = "https://bedrock.${region}.amazonaws.com/inference-profiles?maxResults=1";
    }
  );
  keyAdmin = pkgs.writeShellApplication {
    name = "bedrock-key-admin";
    text = ''
      exec ${python}/bin/python3 -I ${keyAdminScript} ${keyAdminRuntime} "$@"
    '';
  };
  configRuntime = pkgs.writeText "bedrock-config-runtime.json" (
    builtins.toJSON (
      runtimeData
      // {
        grok_key_helper = "${keyHelper}/bin/bedrock-api-key";
        claude_launcher = "${claudeLauncher}/bin/claude-bedrock";
      }
    )
  );
  configCommand = pkgs.writeShellApplication {
    name = "bedrock-grok-config";
    text = ''
      exec ${python}/bin/python3 -I ${configScript} ${configRuntime} "$@"
    '';
  };
  verifyCommand = pkgs.writeShellApplication {
    name = "bedrock-verify";
    text = ''
      exec ${python}/bin/python3 -I ${verifyScript} ${configRuntime} "$@"
    '';
  };
  manifest = pkgs.writeText "bedrock-build-manifest.json" (
    builtins.toJSON {
      grok_key_helper = "${keyHelper}/bin/bedrock-api-key";
      grok_launcher = "${grokLauncher}/bin/grok-bedrock";
      claude_launcher = "${claudeLauncher}/bin/claude-bedrock";
      key_admin = "${keyAdmin}/bin/bedrock-key-admin";
      grok_config = "${configCommand}/bin/bedrock-grok-config";
      verify = "${verifyCommand}/bin/bedrock-verify";
      inherit (runtimeData) doppler_run;
      inherit (runtimeData) python;
      grok_script = toString grokScript;
      claude_script = toString claudeScript;
      key_admin_script = toString keyAdminScript;
      key_admin_runtime = toString keyAdminRuntime;
      grok_policy = toString grokPolicySource;
      process_control = toString processControl;
      runtime_config = toString runtime;
      config_runtime = toString configRuntime;
      claude_overlay = toString claudeOverlay;
      empty_aws_config = toString emptyConfig;
      empty_aws_credentials = toString emptyCredentials;
    }
  );
  manifestCommand = pkgs.writeShellApplication {
    name = "bedrock-build-manifest";
    text = ''
      printf '%s\n' ${manifest}
    '';
  };
in
assert overlayChecks;
{
  packages = [
    keyHelper
    grokLauncher
    claudeLauncher
    keyAdmin
    configCommand
    verifyCommand
    manifestCommand
  ];
  files = {
    "grok/bin/bedrock-api-key".source = "${keyHelper}/bin/bedrock-api-key";
    "claude/bedrock-settings.json".source = claudeOverlay;
    "bedrock-api-key/build-manifest.json".source = manifest;
  };
}
