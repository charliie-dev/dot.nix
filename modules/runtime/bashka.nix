{
  config,
  lib,
  pkgs,
  ...
}:
let
  python = pkgs.python3;
  parser = python.withPackages (ps: [
    ps.tree-sitter
    ps.tree-sitter-bash
  ]);
  policy = pkgs.writeText "bashka-agent-policy.toml" (
    builtins.readFile ../../conf.d/bashka/agent-policy.toml
  );
  entry = "${config.xdg.configHome}/bashka/agent-run";
  handler = "${config.xdg.configHome}/bashka/pre-tool-use";
  failureHandler = "${config.xdg.configHome}/bashka/post-tool-use-failure";
  claudeDir = "${config.xdg.configHome}/claude";
  precompact = "${claudeDir}/hooks/precompact-handoff.sh";
  bashkaBinary = "${config.xdg.dataHome}/mise/installs/github-dmtr-kovalenko-bashka/latest/bashka";
  inherit (pkgs.stdenv.hostPlatform) isDarwin;
  script =
    name: source: replacements:
    pkgs.writeTextFile {
      inherit name;
      executable = true;
      text =
        "#!${python}/bin/python3 -IS\n"
        + builtins.replaceStrings (map (key: ''"${key}"'') (
          builtins.attrNames replacements
        )) (builtins.attrValues replacements) (builtins.readFile source);
    };
  registerHooks = script "bashka-register-hooks" ../../conf.d/bashka/register_hooks.py {
    "@handler@" = builtins.toJSON handler;
    "@failureHandler@" = builtins.toJSON failureHandler;
    "@precompact@" = builtins.toJSON precompact;
    "@settings@" = builtins.toJSON "${claudeDir}/settings.json";
    "@enabled@" = builtins.toJSON (
      if isDarwin then
        [
          "PreToolUse"
          "PostToolUseFailure"
          "PreCompact"
          "Stop"
        ]
      else
        [ "PreToolUse" ]
    );
  };
in
{
  # Darwin only: merges the hooks register_hooks.py owns into Claude's settings.json on
  # every switch, leaving PreToolUse alone while Bashka is missing. Any registration
  # failure only warns, so the switch still succeeds; a concurrent cc/gb write is
  # detected only up to the last check before the replace.
  home.activation.registerClaudeHooks = lib.mkIf isDarwin (
    lib.hm.dag.entryAfter [ "linkGeneration" ] ''
      claudeHooksGuard=""
      if [ ! -x ${lib.escapeShellArg bashkaBinary} ]; then
        claudeHooksGuard=--without-guard
        warnEcho ${lib.escapeShellArg "Bashka is not installed at ${bashkaBinary}, so the PreToolUse guard (which blocks every Bash call when it cannot start) was left as it is: not added, and an existing registration not checked or upgraded. Run mise install, then switch again."}
      fi
      if ! run env TMPDIR=${lib.escapeShellArg claudeDir} ${registerHooks} install --settings-idle --quiet $claudeHooksGuard; then
        warnEcho ${lib.escapeShellArg "Claude hooks were not fully registered. Fix the reason above, then run ${config.xdg.configHome}/bashka/register-hooks install --settings-idle"}"''${claudeHooksGuard:+ $claudeHooksGuard}"${lib.escapeShellArg " (stop cc/gb first if it was a concurrent settings modification)."}
      fi
    ''
  );

  xdg.configFile = {
    # force: skips the collision check, so a hand-installed copy that differs is
    # replaced; an identical one stays a regular file (linkGeneration skips it) until
    # the source changes.
    "claude/hooks/precompact-handoff.sh" = lib.mkIf isDarwin {
      source = ../../conf.d/claude-hooks/precompact-handoff.sh;
      force = true;
    };
    "bashka/pre-tool-use".source = script "bashka-pre-tool-use" ../../conf.d/bashka/pre_tool_use.py {
      "@parserSite@" = builtins.toJSON "${parser}/${python.sitePackages}";
      "@entry@" = builtins.toJSON entry;
    };
    "bashka/post-tool-use-failure".source =
      script "bashka-post-tool-use-failure" ../../conf.d/bashka/post_tool_use_failure.py
        { };
    # Grok reads Claude's settings (~/.claude -> this config) for PostToolUseFailure, but
    # reports a non-zero shell exit as PostToolUse; register that event for Grok only.
    "grok/hooks/bashka.json".text = builtins.toJSON {
      hooks.PostToolUse = [
        {
          matcher = "Bash";
          hooks = [
            {
              type = "command";
              command = failureHandler;
              timeout = 5;
            }
          ];
        }
      ];
    };
    "bashka/agent-run".source = script "bashka-agent-run" ../../conf.d/bashka/agent_run.py {
      "@binary@" = builtins.toJSON bashkaBinary;
      "@policy@" = builtins.toJSON (toString policy);
      "@bashBin@" = builtins.toJSON "${pkgs.bash}/bin";
    };
    "bashka/register-hooks".source = registerHooks;
  };
}
