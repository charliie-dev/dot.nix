{ lib, pkgs, ... }:
let
  pluginSpecs = [
    # zsh-smartcache must be available before integrations.nix runs.
    { repo = "QuarticCat/zsh-smartcache"; }
    # Deferred plugins run FIFO after .zshrc has completed.
    {
      repo = "Aloxaf/fzf-tab";
      kind = "defer";
    }
    # Syntax highlighting is zsh-patina (modules/apps/patina.nix), which
    # loads at order 545 so it is in place before this plugin list.
    {
      repo = "zsh-users/zsh-autosuggestions";
      kind = "defer";
    }
    {
      repo = "zsh-users/zsh-history-substring-search";
      kind = "defer";
    }
    {
      repo = "MichaelAquilina/zsh-you-should-use";
      kind = "defer";
    }
  ]
  ++ lib.optionals pkgs.stdenv.hostPlatform.isDarwin [
    {
      repo = "mattmc3/zephyr";
      path = "plugins/homebrew";
    }
    {
      repo = "mattmc3/zephyr";
      path = "plugins/macos";
    }
  ];
  renderedPlugins = import ./antidote-bundle.nix pluginSpecs;
  bundleBytes = builtins.concatStringsSep "\n" renderedPlugins + "\n";
  loaderSettings = {
    antidoteSource = "${pkgs.antidote}/share/antidote/antidote.zsh";
    homeDirectory = "\${XDG_CACHE_HOME:-$HOME/.cache}/antidote";
    mkdir = "${pkgs.coreutils}/bin/mkdir";
    staticDirectory = "home-manager";
    staticNamePrefix = "home-manager-";
    staticNameSuffix = ".zsh";
    useFriendlyNames = true;
  };
  bundleHash = builtins.substring 0 12 (
    builtins.hashString "sha256" (
      builtins.toJSON {
        inherit bundleBytes loaderSettings;
      }
    )
  );
  bundleFile = pkgs.writeText "home-manager-antidote-bundle-${bundleHash}" bundleBytes;
in
{
  antidote = {
    enable = false;
    package = pkgs.antidote;
    plugins = renderedPlugins;
    inherit (loaderSettings) useFriendlyNames;
  };

  # Upstream programs.zsh.antidote keeps its static file at a shared, predictable
  # /tmp/tmp_hm_zsh_plugins.zsh-<hash>. This loader keeps it in a 0700 directory under the
  # XDG cache instead; modules/apps/default.nix asserts upstream stays disabled.
  # Plugins are sourced at top level, not inside a function, so their globals stay global.
  initContent = lib.mkOrder 550 ''
    ## home-manager/antidote begin
    source ${lib.escapeShellArg loaderSettings.antidoteSource}
    zstyle ':antidote:bundle' use-friendly-names 'yes'
    zstyle ':antidote:bundle' file ${lib.escapeShellArg bundleFile}
    zstyle ':antidote:home' dir "${loaderSettings.homeDirectory}"
    _hm_antidote_static="$(antidote home)/${loaderSettings.staticDirectory}/${loaderSettings.staticNamePrefix}${bundleHash}${loaderSettings.staticNameSuffix}"
    _hm_antidote_umask="$(umask)"
    umask 077
    if ${lib.escapeShellArg loaderSettings.mkdir} -p -m 0700 -- "''${_hm_antidote_static:h}"; then
      zstyle ':antidote:static' file "$_hm_antidote_static"
      antidote load ${lib.escapeShellArg bundleFile} "$_hm_antidote_static"
    fi
    umask "$_hm_antidote_umask"
    unset _hm_antidote_static _hm_antidote_umask
    ## home-manager/antidote end
  '';
}
