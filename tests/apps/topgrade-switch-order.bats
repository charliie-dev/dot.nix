#!/usr/bin/env bats
# ci-covers: conf.d/topgrade/* modules/apps/topgrade.nix modules/runtime/topgrade.nix modules/apps/nh.nix

load "../lib/home-config"

# The pinned nixpkgs topgrade runs the host's generated config, so the suite runs wherever nix
# does, CI included, instead of depending on a topgrade on PATH. programs.topgrade.package is the
# runtime stub that downloads the release on first use, so it is not used here.
build_nixpkgs() {
  nix build --no-link --print-out-paths --impure --expr \
    "let f = builtins.getFlake \"path:$REPO\"; system = f.homeConfigurations.\"$(home_config_name)\".pkgs.stdenv.hostPlatform.system; in (builtins.getAttr system f.inputs.nixpkgs.legacyPackages).$1"
}

setup_file() {
  require_home_config
  TOPGRADE_CONFIG=$(nix build --no-link --print-out-paths --impure --expr \
    "let f = builtins.getFlake \"path:$REPO\"; in f.homeConfigurations.\"$(home_config_name)\".config.xdg.configFile.\"topgrade.toml\".source")
  TOPGRADE_BIN="$(build_nixpkgs topgrade)/bin/topgrade"
  GIT_BIN="$(build_nixpkgs git)/bin/git"
  NIX_BIN=$(command -v nix)
  export TOPGRADE_CONFIG TOPGRADE_BIN GIT_BIN NIX_BIN
}

@test "topgrade runs determinate before one home-manager switch, then brew on macOS" {
  home="$BATS_TEST_TMPDIR/home"
  bin="$BATS_TEST_TMPDIR/bin"
  mkdir -p "$home/.config/topgrade.d" "$bin"
  cp "$TOPGRADE_CONFIG" "$home/.config/topgrade.toml"
  cp "$REPO/conf.d/topgrade/disable.toml" "$home/.config/topgrade.d/disable.toml"

  # The steps under test only show up when their tool is on PATH. The stubs are never executed
  # in a dry run; nh and determinate-nixd are there so that nix_handler = "autodetect" or a
  # re-enabled built-in nix step would show in the output. Nix itself identifies Determinate.
  # Homebrew only exists on the macOS hosts; on Linux topgrade's Cask step fails outright, so a
  # brew stub there would test a setup no host has.
  tools=(home-manager nh determinate-nixd)
  [[ "$OSTYPE" != darwin* ]] || tools+=(brew)
  for tool in "${tools[@]}"; do
    printf '#!/bin/sh\nexit 0\n' > "$bin/$tool"
    chmod +x "$bin/$tool"
  done
  ln -s "$GIT_BIN" "$bin/git"
  ln -s "$NIX_BIN" "$bin/nix"
  for repo in nvim home-manager; do
    "$GIT_BIN" init -q "$home/.config/$repo"
    "$GIT_BIN" -C "$home/.config/$repo" remote add origin "https://example.invalid/$repo.git"
  done
  # Hosts export NH_HOME_FLAKE (modules/apps/nh.nix); topgrade prefers nh only when it names a
  # directory with a flake.nix.
  touch "$home/.config/home-manager/flake.nix"

  run env -i HOME="$home" XDG_CONFIG_HOME="$home/.config" TMPDIR="$BATS_TEST_TMPDIR" \
    NH_HOME_FLAKE="$home/.config/home-manager" TERM=dumb PATH="$bin:/usr/bin:/bin" \
    "$TOPGRADE_BIN" --dry-run
  [ "$status" -eq 0 ] || { printf '%s\n' "$output"; false; }

  config_errors=$(printf '%s\n' "$output" | grep -Eic 'unknown variant|configuration.*error|failed to (parse|deserialize)' || true)
  switch_count=$(printf '%s\n' "$output" | grep -Ec 'nh home switch|home-manager switch' || true)
  determinate_count=$(printf '%s\n' "$output" | grep -Fc 'determinate-nixd upgrade' || true)
  channel_count=$(printf '%s\n' "$output" | grep -Fc 'nix-channel --update' || true)
  profile_count=$(printf '%s\n' "$output" | grep -Fc 'nix-env --upgrade' || true)
  git_line=$(printf '%s\n' "$output" | grep -n 'Git repositories' | head -n 1 | cut -d: -f1)
  determinate_line=$(printf '%s\n' "$output" | grep -nF 'determinate-nixd upgrade' | head -n 1 | cut -d: -f1)
  home_manager_line=$(printf '%s\n' "$output" | grep -nE 'home-manager switch[[:space:]]*$' | head -n 1 | cut -d: -f1)

  [ "$config_errors" -eq 0 ]
  [ "$switch_count" -eq 1 ]
  [ "$determinate_count" -eq 1 ]
  [ "$channel_count" -eq 0 ]
  [ "$profile_count" -eq 0 ]
  [ "$git_line" -lt "$determinate_line" ]
  [ "$determinate_line" -lt "$home_manager_line" ]
  if [[ "$OSTYPE" == darwin* ]]; then
    [[ "$output" == *"home-manager switch"*"brew upgrade --formula"*"- Cask"* ]]
  fi
}
