let
  flake = builtins.getFlake "path:${toString ../../..}";
  pkgs = flake.inputs.nixpkgs.legacyPackages.${builtins.currentSystem};
  root = builtins.getEnv "AGENT_GUARD_TEST_ROOT";
  module = import ../../../modules/runtime/agent-guard.nix {
    inherit pkgs;
    config.xdg.configHome = "${root}/config";
  };
  file = name: {
    inherit name;
    path = module.xdg.configFile."agent-guard/${name}".source;
  };
in
assert root != "";
pkgs.linkFarm "agent-guard-tests" [
  (file "pre-tool-use")
  (file "session-start")
  (file "bin/rm")
  (file "prod-targets.toml")
  {
    name = "python";
    path = pkgs.python3;
  }
  {
    name = "git";
    path = pkgs.git;
  }
]
