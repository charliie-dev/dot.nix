let
  flake = builtins.getFlake "path:${toString ../../..}";
  pkgs = flake.inputs.nixpkgs.legacyPackages.${builtins.currentSystem};
  root = builtins.getEnv "BASHKA_TEST_ROOT";
  hmLib = import "${flake.inputs.home-manager}/modules/lib/stdlib-extended.nix" pkgs.lib;
  load =
    hostPkgs:
    import ../../../modules/runtime/bashka.nix {
      pkgs = hostPkgs;
      lib = hmLib;
      config.xdg = {
        configHome = "${root}/config";
        dataHome = "${root}/data";
      };
    };
  # hmLib supplies lib.hm.dag for home.activation, which gating.json and activation.sh
  # evaluate.
  module = load pkgs;
  darwin = load flake.inputs.nixpkgs.legacyPackages.aarch64-darwin;
  linux = load flake.inputs.nixpkgs.legacyPackages.x86_64-linux;
  gating = host: {
    activation = host.home.activation.registerClaudeHooks.condition;
    after = host.home.activation.registerClaudeHooks.content.after;
    precompact = host.xdg.configFile."claude/hooks/precompact-handoff.sh".condition;
    force = host.xdg.configFile."claude/hooks/precompact-handoff.sh".content.force;
    files = builtins.attrNames host.xdg.configFile;
    grok = builtins.fromJSON host.xdg.configFile."grok/hooks/bashka.json".text;
    register =
      builtins.unsafeDiscardStringContext
        host.xdg.configFile."bashka/register-hooks".source.text;
  };
  scripts =
    map
      (name: {
        inherit name;
        path = module.xdg.configFile."bashka/${name}".source;
      })
      [
        "pre-tool-use"
        "post-tool-use-failure"
        "agent-run"
        "register-hooks"
      ];
in
assert root != "";
pkgs.linkFarm "bashka-hook-tests" (
  scripts
  ++ [
    {
      name = "python";
      path = pkgs.python3;
    }
    {
      name = "bash";
      path = pkgs.bash;
    }
    {
      name = "gating.json";
      path = pkgs.writeText "gating.json" (
        builtins.toJSON {
          darwin = gating darwin;
          linux = gating linux;
        }
      );
    }
    {
      name = "activation.sh";
      path = pkgs.writeText "activation.sh" module.home.activation.registerClaudeHooks.content.data;
    }
    {
      name = "precompact-handoff.sh";
      path = module.xdg.configFile."claude/hooks/precompact-handoff.sh".content.source;
    }
    {
      name = "home-manager.sh";
      path = "${flake.inputs.home-manager}/lib/bash/home-manager.sh";
    }
  ]
)
