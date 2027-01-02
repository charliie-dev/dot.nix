{
  config,
  pkgs,
  lib,
  src,
  roles ? [ ],
  nvidiaGpu ? false,
  enableSecrets ? false,
  ...
}:
let
  packageSets = import ./_packages.nix { inherit pkgs; };
  validRoles = builtins.attrNames packageSets.roles;
  getRolePackages =
    role:
    if builtins.hasAttr role packageSets.roles then
      packageSets.roles.${role}
    else
      throw "unknown app role '${role}'; valid roles: ${lib.concatStringsSep ", " validRoles}";
  rolePackages = lib.concatMap getRolePackages roles;
  nvidiaPackages = lib.optionals nvidiaGpu packageSets.capabilities.nvidiaGpu;

  # Auto-discover program fragments from this directory. Convention:
  # <name>.nix returns { <name> = { ... }; }; helpers prefix with `_`.
  appFiles = lib.filterAttrs (
    name: type:
    type == "regular"
    && lib.hasSuffix ".nix" name
    && !(builtins.elem name [
      "default.nix"
      "aube.nix"
      "carapace.nix"
      "catppuccin.nix"
      "ghostty.nix"
      "glow.nix"
      "hunk.nix"
      "patina.nix"
      "rex.nix"
      "rotter.nix"
      "ssh.nix"
      "terraform.nix"
      "tombi.nix"
      "wget.nix"
    ])
    && !(lib.hasPrefix "_" name)
  ) (builtins.readDir ./.);
  appArgs = {
    inherit
      config
      pkgs
      lib
      src
      ;
  };
  loadApp =
    filename:
    let
      raw = import (./. + "/${filename}");
      fragmentArgs =
        appArgs
        // lib.optionalAttrs (filename == "zsh.nix") {
          inherit enableSecrets;
        };
      app = if lib.isFunction raw then raw fragmentArgs else raw;
    in
    if lib.isAttrs app && app != { } then
      app
    else
      throw "modules/apps/${filename}: expected non-empty attrset, got ${builtins.typeOf app}";
in
{
  # Full app modules live beside the fragments but bypass programs.* wrapping.
  imports = [
    ./aube.nix
    ./carapace.nix
    ./catppuccin.nix
    ./ghostty.nix
    ./glow.nix
    ./hunk.nix
    ./patina.nix
    ./rex.nix
    ./rotter.nix
    ./ssh.nix
    ./terraform.nix
    ./tombi.nix
    ./wget.nix
  ];

  assertions =
    let
      initContent = config.programs.zsh.initContent;
      loaderCount = builtins.length (lib.splitString "## home-manager/antidote begin" initContent) - 1;
    in
    [
      # zsh/plugins.nix replaces upstream programs.zsh.antidote, whose static file lives at a
      # shared, predictable /tmp path. Fail evaluation if upstream comes back or the loader is
      # duplicated.
      {
        assertion =
          !config.programs.zsh.antidote.enable
          && !lib.hasInfix "/tmp/tmp_hm_zsh_plugins" initContent
          && loaderCount == 1;
        message = "zsh must load antidote only through modules/apps/zsh/plugins.nix (no upstream programs.zsh.antidote, no /tmp static file); found ${toString loaderCount} loader block(s)";
      }
      # git.nix rewrites private Go modules to SSH. A rewrite must stay scoped to one GitHub
      # organization with a trailing slash, or it captures public repos and sibling org names.
      {
        assertion = lib.all (
          rewrite: builtins.match "https://github\\.com/[A-Za-z0-9-]+/" rewrite.insteadOf != null
        ) (builtins.attrValues (config.programs.git.settings.url or { }));
        message = "programs.git.settings.url insteadOf must be https://github.com/<org>/ with a trailing slash";
      }
    ];

  home.packages = lib.unique (packageSets.common ++ rolePackages ++ nvidiaPackages);
  programs = lib.mkMerge (map loadApp (builtins.attrNames appFiles));
}
