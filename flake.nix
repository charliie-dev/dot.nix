{
  description = "Home Manager configuration";
  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";

    home-manager = {
      url = "github:nix-community/home-manager";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nix-index-database = {
      url = "github:nix-community/nix-index-database";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    sops-nix = {
      url = "github:Mic92/sops-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    treefmt-nix = {
      url = "github:numtide/treefmt-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nixgl.url = "github:nix-community/nixGL";

    catppuccin.url = "github:catppuccin/nix/main";
    nix-filter.url = "github:numtide/nix-filter";
    snitch.url = "github:karol-broda/snitch";

    nix-src = {
      url = "github:DeterminateSystems/nix-src";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs =
    {
      self,
      sops-nix,
      catppuccin,
      home-manager,
      nix-filter,
      nix-index-database,
      nix-src,
      nixgl,
      nixpkgs,
      snitch,
      treefmt-nix,
      ...
    }:
    let
      systems = [
        "aarch64-darwin"
        "aarch64-linux"
        "x86_64-linux"
      ];
      eachSystem = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
      treefmtEval = eachSystem (pkgs: treefmt-nix.lib.evalModule pkgs ./treefmt.nix);
      inherit (nixpkgs) lib;

      src = nix-filter.lib.filter {
        root = ./.;
        include = [
          "conf.d"
          "modules"
          "flake.nix"
          "hosts.nix"
        ];
      };

      # Bootstrap verified upstream binaries and their generated support assets on first use.
      binaryStubsOverlay = import ./modules/runtime/binary-stubs.nix { inherit lib; };

      hm_ver = "26.05";
      hosts = import ./hosts.nix;

      mkHost =
        name: hostCfg:
        let
          enableSecrets = hostCfg.enableSecrets or false;
          enableSshSecrets = hostCfg.enableSshSecrets or enableSecrets;
          enableSigningAgent = hostCfg.enableSigningAgent or false;
          nvidiaGpu = hostCfg.nvidiaGpu or false;
          # General rule: doCheck=false is only worth setting on a package we
          # are ALREADY forced to rebuild locally (e.g. the determinate-nix
          # override below pulls nurl off cache). On a package that still
          # substitutes from cache.nixos.org it just flips the hash and forces a
          # needless local rebuild — which is why there is no neovim overlay:
          # neovim-unwrapped is cached and a local rebuild is a heavy C compile.
          #
          # bat-extras.batman is the deliberate exception. Its derivation is
          # `dontBuild = 1` with an installPhase of `cp` + wrapProgram, so the
          # forced-local rebuild costs ~nothing. In return, doCheck=false drops
          # nushell/fish/zsh (batman's nativeCheckInputs) so they never land in
          # the /nix/store at all, even after a nixpkgs bump makes batman a
          # cache miss. We don't use nushell and don't want it pulled in.
          batExtrasOverlay = _: prev: {
            bat-extras = prev.bat-extras // {
              batman = prev.bat-extras.batman.overrideAttrs (_: {
                doCheck = false;
              });
            };
          };
          determinateNixOverlay =
            _final: prev:
            let
              # nix-src exposes its component scope as `nixComponents2` only via
              # the `internal` overlay (the public `default` overlay just sets a
              # nix-everything `nix`). Re-layer it onto our pkgs so components
              # build against our nixpkgs.
              #
              # nix-src's packaging/dependencies.nix builds on `pkgs.boost189`
              # (it avoids 1.91 for a boost.url regression), and nixpkgs has
              # removed 1.89. Hand it 1.90, the nearest release before 1.91,
              # until nix-src moves off 1.89.
              nixPkgs = (prev.extend (_: p: { boost189 = p.boost190; })).extend nix-src.overlays.internal;
              # nix-src still injects Boost PR 337, but nixpkgs now carries the
              # same backport after its prerequisite patch. Applying both fails.
              duplicateBoostPatch = "${nix-src}/packaging/patches/0001-Fix-uncaught_exceptions-not-accounting-for-forced_un.patch";
              nixBoost = nixPkgs.nixDependencies2.boost.overrideAttrs (prevAttrs: {
                patches = builtins.filter (patch: toString patch != duplicateBoostPatch) (prevAttrs.patches or [ ]);
              });
              # nix-src already forces this patched libgit2 to build locally.
              # Its package checks do not contribute to the installed outputs.
              nixLibgit2 = nixPkgs.nixDependencies2.libgit2.overrideAttrs (_: {
                doCheck = false;
                doInstallCheck = false;
              });
              # Drop the wasmtime (Rust) compile: enableWasm only powers
              # `builtins.wasm` (call WebAssembly modules during eval), which we
              # never use, and wasmtime is a custom determinate build that is
              # never cached.
              nixComponents = nixPkgs.nixComponents2.overrideScope (
                _finalC: prevC: {
                  nix-fetchers = prevC.nix-fetchers.override { libgit2 = nixLibgit2; };
                  nix-util = prevC.nix-util.override { boost = nixBoost; };
                  nix-expr = prevC.nix-expr.override {
                    boost = nixBoost;
                    enableWasm = false;
                  };
                  # meson >= 1.12 treats libstore's `build/` source subdir as
                  # generated output when the builddir is also `build`.
                  nix-store =
                    (prevC.nix-store.override {
                      boost = nixBoost;
                      enableWasm = false;
                    }).overrideAttrs
                      { mesonBuildDir = "meson-build"; };
                }
              );
              # Use nix-cli, not nix-everything: nix-cli deliberately excludes
              # the C++ test suite (nix-expr-tests, nix-functional-tests, …),
              # which is never cached for our build and OOM-kills low-memory
              # hosts. nix-cli is also how upstream nixpkgs defines `nix`.
              #
              # Drop Sentry crash-reporting: it pulls sentry-native (bundles
              # crashpad) as an extra local C++ compile we don't want, and we
              # already disable Determinate telemetry at runtime. Both the
              # buildInput and the crashpad-handler mesonFlag must go — the flag
              # embeds ${sentry-native}, which alone would force the build.
              determinateNix = nixComponents.nix-cli.overrideAttrs (prevAttrs: {
                # Newer libc++ marks std::optional::value() [[nodiscard]], and
                # nix-src builds with -Werror=unused-result, so the deliberate
                # empty-optional access in `nix crash` fails to compile.
                # Upstream fix: https://github.com/DeterminateSystems/nix-src/pull/822
                # --replace-fail breaks loudly once upstream fixes it; drop then.
                postPatch = (prevAttrs.postPatch or "") + ''
                  substituteInPlace crash.cc \
                    --replace-fail 'opt.value();' '(void) opt.value();'
                '';
                buildInputs = builtins.filter (
                  p: !(lib.hasInfix "sentry-native" (p.name or ""))
                ) prevAttrs.buildInputs;
                mesonFlags =
                  builtins.filter (
                    f: !(lib.hasInfix "sentry" f || lib.hasInfix "crashpad-handler" f)
                  ) prevAttrs.mesonFlags
                  ++ [ (lib.mesonEnable "sentry" false) ];
              });
            in
            {
              determinate-nix = determinateNix;
              nixos-option = prev.nixos-option.override { nix = determinateNix; };
              # nurl is forced local because of the nix override; skip its tests too.
              nurl = (prev.nurl.override { nix = determinateNix; }).overrideAttrs (_: {
                doCheck = false;
                doInstallCheck = false;
              });
            };
          overlays = [
            binaryStubsOverlay
            batExtrasOverlay
            determinateNixOverlay
          ]
          ++ lib.optional nvidiaGpu nixgl.overlay;
          pkgsConfig = {
            allowUnfree = true;
          }
          // lib.optionalAttrs nvidiaGpu { nvidia.acceptLicense = true; };

          silentModule = if hostCfg.silent or false then { news.display = "silent"; } else { };
        in
        assert lib.assertMsg (
          !nvidiaGpu || lib.hasSuffix "-linux" hostCfg.system
        ) "host ${name}: nvidiaGpu requires a Linux system";
        home-manager.lib.homeManagerConfiguration {
          pkgs = import nixpkgs {
            inherit (hostCfg) system;
            inherit overlays;
            config = pkgsConfig;
          };
          extraSpecialArgs = {
            inherit
              src
              enableSecrets
              enableSshSecrets
              enableSigningAgent
              nixgl
              nvidiaGpu
              ;
            inherit (hostCfg) roles;
          };
          modules = [
            "${src}/modules/default.nix"
            sops-nix.homeManagerModules.sops
            catppuccin.homeModules.catppuccin
            nix-index-database.homeModules.nix-index
            snitch.homeManagerModules.default
            (
              {
                home = {
                  username = "charles";
                  inherit (hostCfg) homeDirectory;
                  stateVersion = hm_ver;
                };
              }
              // silentModule
            )
          ];
        };

      # B1: Shared eval — build direct hosts once, alias shared hosts
      directHosts = lib.filterAttrs (_: h: !(h ? sharedConfig)) hosts;
      sharedHosts = lib.filterAttrs (_: h: h ? sharedConfig) hosts;
      directConfigs = builtins.mapAttrs mkHost directHosts;
      sharedConfigs = lib.mapAttrs (
        name: hostCfg:
        let
          baseName = hostCfg.sharedConfig;
          baseHost =
            directHosts.${baseName} or (throw "shared host ${name}: ${baseName} is not a direct host");
          overrides = builtins.removeAttrs hostCfg [ "sharedConfig" ];
          effectiveOverrides = lib.filterAttrs (
            key: value: !(builtins.hasAttr key baseHost) || baseHost.${key} != value
          ) overrides;
        in
        if effectiveOverrides == { } then
          directConfigs.${baseName}
        else
          mkHost name (baseHost // effectiveOverrides)
      ) sharedHosts;
    in
    {
      formatter = eachSystem (pkgs: treefmtEval.${pkgs.stdenv.hostPlatform.system}.config.build.wrapper);
      checks = eachSystem (pkgs: {
        formatting = treefmtEval.${pkgs.stdenv.hostPlatform.system}.config.build.check self;
      });

      homeConfigurations = directConfigs // sharedConfigs;
      lib.mkHomeConfiguration = mkHost;
    };
}
