{
  imports = [
    ./core.nix
    ./apps
    ./platform
    ./runtime/agent-guard.nix
    ./runtime/agent-hooks.nix
    ./runtime/bashka.nix
    ./runtime/claude-agents.nix
    ./runtime/docker.nix
    ./runtime/main-pre-push.nix
    ./runtime/mise.nix
    ./runtime/neovim.nix
    ./runtime/topgrade.nix
    ./secrets/doppler.nix
    ./secrets/sops.nix
  ];
}
