{
  config,
  pkgs,
  ...
}:
let
  python = pkgs.python3;
  parser = python.withPackages (ps: [
    ps.tree-sitter
    ps.tree-sitter-bash
  ]);
  dir = "${config.xdg.configHome}/agent-guard";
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
in
{
  # Hook registration stays by hand in Claude's settings.json (see
  # conf.d/agent-guard/README.md): the PreToolUse hook blocks every Bash call when its
  # executable is missing, so it is registered only after a switch has installed it.
  xdg.configFile = {
    "agent-guard/pre-tool-use".source =
      script "agent-guard-pre-tool-use" ../../conf.d/agent-guard/pre_tool_use.py
        {
          "@parserSite@" = builtins.toJSON "${parser}/${python.sitePackages}";
          "@targets@" = builtins.toJSON "${dir}/prod-targets.toml";
          "@git@" = builtins.toJSON "${pkgs.git}/bin/git";
        };
    "agent-guard/session-start".source =
      script "agent-guard-session-start" ../../conf.d/agent-guard/session_start.py
        {
          "@bin@" = builtins.toJSON "${dir}/bin";
          "@git@" = builtins.toJSON "${pkgs.git}/bin/git";
        };
    "agent-guard/bin/rm".source = script "agent-guard-rm" ../../conf.d/agent-guard/rm.py { };
    "agent-guard/prod-targets.toml".source = ../../conf.d/agent-guard/prod-targets.toml;
  };
}
