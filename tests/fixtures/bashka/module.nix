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
  # The native fixture runs a pinned Bashka release instead of whatever mise installed on the
  # developer machine, so CI runners get the same binary. Linux takes the static musl build.
  nativeAssets = {
    aarch64-darwin = {
      target = "aarch64-apple-darwin";
      hash = "sha256-tKI9Q2EhKuWCpbFQK016XXhWWKm/MUKwKoSB9jj7LJ8=";
    };
    x86_64-darwin = {
      target = "x86_64-apple-darwin";
      hash = "sha256-28hDXm09rq4Vu54bPtlP7TP3P4aqIQ/32sAk2Jp7y9Q=";
    };
    aarch64-linux = {
      target = "aarch64-unknown-linux-musl";
      hash = "sha256-j+0FrgFYRkyj8+pKGuOGveThNHJH9Zxo0MeQMqJp6tc=";
    };
    x86_64-linux = {
      target = "x86_64-unknown-linux-musl";
      hash = "sha256-ZCY6uy6/yIwrVrL+pHRKwedVNoHPMgwu+lk/LBtioeY=";
    };
  };
  nativeAsset = nativeAssets.${builtins.currentSystem};
  # Flat hashes match the sha256 digests GitHub lists for each release asset.
  nativeDownload = pkgs.fetchurl {
    url = "https://github.com/dmtrKovalenko/bashka/releases/download/v0.12.0/bashka-${nativeAsset.target}";
    inherit (nativeAsset) hash;
  };
  native = pkgs.runCommand "bashka-native" { } "install -m755 ${nativeDownload} $out";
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
      name = "bashka";
      path = native;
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
