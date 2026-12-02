{
  lib,
  pkgs,
  ...
}:
let
  python = pkgs.python3;
  inherit (pkgs.stdenv.hostPlatform) isDarwin;
  script =
    name: interpreter: source: replacements:
    pkgs.writeTextFile {
      inherit name;
      executable = true;
      text =
        "#!${interpreter}\n"
        + builtins.replaceStrings (builtins.attrNames replacements) (builtins.attrValues replacements) (
          builtins.readFile source
        );
    };
  pythonHook = name: source: script name "${python}/bin/python3 -IS" source { };
in
{
  # Hook registration stays by hand in Claude's settings.json (see
  # conf.d/agent-hooks/README.md), after a switch has installed these files. ccsi, which
  # the code-search gate points to, comes from mise (modules/apps/mise.nix).
  xdg.configFile = {
    "agent-hooks/cd-cwd-nudge".source =
      script "agent-hooks-cd-cwd-nudge" "${pkgs.bash}/bin/bash" ../../conf.d/agent-hooks/cd_cwd_nudge.sh
        { "@jq@" = "${pkgs.jq}/bin/jq"; };
    "agent-hooks/dotenv-read-gate".source =
      pythonHook "agent-hooks-dotenv-read-gate" ../../conf.d/agent-hooks/dotenv_read_gate.py;
    "agent-hooks/code-search-root-gate".source =
      pythonHook "agent-hooks-code-search-root-gate" ../../conf.d/agent-hooks/code_search_root_gate.py;
    # Uses macOS sips.
    "agent-hooks/read-image-shrink" = lib.mkIf isDarwin {
      source = pythonHook "agent-hooks-read-image-shrink" ../../conf.d/agent-hooks/read_image_shrink.py;
    };
    "agent-hooks/always-on-size-gate".source =
      pythonHook "agent-hooks-always-on-size-gate" ../../conf.d/agent-hooks/always_on_size_gate.py;
    "agent-hooks/skill-description-gate".source =
      script "agent-hooks-skill-description-gate" "${pkgs.bash}/bin/bash"
        ../../conf.d/agent-hooks/skill_description_gate.sh
        { "@jq@" = "${pkgs.jq}/bin/jq"; };
    "agent-hooks/skill-install-scan".source =
      pythonHook "agent-hooks-skill-install-scan" ../../conf.d/agent-hooks/skill_install_scan.py;
    "agent-hooks/gate-authoring-nudge".source =
      script "agent-hooks-gate-authoring-nudge" "${pkgs.bash}/bin/bash"
        ../../conf.d/agent-hooks/gate_authoring_nudge.sh
        { "@jq@" = "${pkgs.jq}/bin/jq"; };
    # One file for three events (preflight / pending / stop); calls `mise run imp:*` from the
    # hook's PATH in repositories with .imp.toml.
    "agent-hooks/imp-contract".source =
      pythonHook "agent-hooks-imp-contract" ../../conf.d/agent-hooks/imp_contract.py;
    # Denies loosening a Contract or .imp.toml without a permit; imp-permit is the command
    # the user runs to issue one (agent-guard asks before an agent runs it).
    "agent-hooks/imp-permit-gate".source =
      pythonHook "agent-hooks-imp-permit-gate" ../../conf.d/agent-hooks/imp_permit_gate.py;
    "agent-hooks/imp-permit".source =
      pythonHook "agent-hooks-imp-permit" ../../conf.d/agent-hooks/imp_permit.py;
    # Calls `claude -p` from the hook's PATH, with the session's provider environment.
    "agent-hooks/ask-explainer".source =
      pythonHook "agent-hooks-ask-explainer" ../../conf.d/agent-hooks/ask_explainer.py;
  };
}
