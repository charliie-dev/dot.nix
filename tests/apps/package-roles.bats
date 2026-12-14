#!/usr/bin/env bats
# ci-covers: modules/apps/_packages.nix modules/apps/default.nix modules/platform/linux.nix

REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
# A misspelled role or nvidiaGpu on a Darwin host in hosts.nix already throws when CI evaluates
# every host. Only the NVIDIA branch, which no current host enables, needs a synthetic host.

setup() {
  bats_require_minimum_version 1.5.0
}

@test "nvidiaGpu drives the NVIDIA integrations and capability package" {
  # Evaluation warnings go to stderr; mixed into $output they break the jq parse.
  run --separate-stderr nix eval --json --impure --expr "
    let
      flake = builtins.getFlake \"path:$REPO\";
      base = {
        system = \"x86_64-linux\";
        roles = [ ];
        homeDirectory = \"$BATS_TEST_TMPDIR/home\";
      };
      plain = flake.lib.mkHomeConfiguration \"plain\" base;
      nvidia = flake.lib.mkHomeConfiguration \"nvidia\" (base // { nvidiaGpu = true; });
      summarize = configuration: {
        hasNixgl = builtins.hasAttr \"nixgl\" configuration.pkgs;
        acceptLicense = configuration.pkgs.config.nvidia.acceptLicense or false;
        installScripts = configuration.config.targets.genericLinux.nixGL.installScripts or null;
        defaultWrapper = configuration.config.targets.genericLinux.nixGL.defaultWrapper or null;
        hasNvtop = builtins.any (package: flake.inputs.nixpkgs.lib.getName package == \"nvtop\")
          configuration.config.home.packages;
      };
    in
    {
      plain = summarize plain;
      nvidia = summarize nvidia;
    }
  "
  [ "$status" -eq 0 ]

  result="$output"
  run jq -e '
    .plain.hasNixgl == false and
    .plain.acceptLicense == false and
    .plain.installScripts == null and
    .plain.defaultWrapper == "mesa" and
    .plain.hasNvtop == false and
    .nvidia.hasNixgl == true and
    .nvidia.acceptLicense == true and
    (.nvidia.installScripts | sort) == ["nvidia", "nvidiaPrime"] and
    .nvidia.defaultWrapper == "nvidiaPrime" and
    .nvidia.hasNvtop == true
  ' <<<"$result"
  [ "$status" -eq 0 ]
}
