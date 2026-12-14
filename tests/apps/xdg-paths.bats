#!/usr/bin/env bats
# ci-covers: modules/apps/bash.nix modules/apps/mise.nix modules/runtime/mise.nix modules/runtime/binary-stubs.nix

load "../lib/home-config"

setup() {
  bats_require_minimum_version 1.5.0
  require_home_config
}

# Evaluates the generated text instead of building .bashrc: the build realises every package the
# file names, a from-source Determinate Nix closure among them, which took 10 minutes in CI.
@test "configured bash startup parses and sources the runtime mise completion" {
  bashrc="$BATS_TEST_TMPDIR/bashrc"
  # completion is where the mise stub generates its Bash completion, relative to XDG_DATA_HOME.
  evaluated=$(nix eval --json --impure --expr \
    "let
      f = builtins.getFlake \"path:$REPO\";
      config = f.homeConfigurations.\"$(home_config_name)\".config;
      assets = config.programs.mise.package.generatedAssets;
    in {
      bashrc = config.home.file.\".bashrc\".source.text;
      completion = (builtins.head (builtins.filter (asset: builtins.elem \"bash\" asset.args) assets)).path;
    }")
  jq -j .bashrc <<<"$evaluated" > "$bashrc"
  completion=$(jq -r .completion <<<"$evaluated")
  [ -n "$completion" ]
  grep -Fq 'activate bash' "$bashrc"
  grep -Fq "share}/$completion\"" "$bashrc"
  run env -u BASH_ENV bash --noprofile --norc -n "$bashrc"
  [ "$status" -eq 0 ]
}

@test "bash creates and writes history in its XDG state directory" {
  test_home="$BATS_TEST_TMPDIR/home"
  mkdir -p "$test_home"
  bashrc=$(nix build --no-link --print-out-paths --impure --expr \
    "let f = builtins.getFlake \"path:$REPO\"; h = f.inputs.home-manager.lib.homeManagerConfiguration {
      pkgs = f.inputs.nixpkgs.legacyPackages.\${builtins.currentSystem};
      modules = [
        ({ config, ... }: {
          programs = import $REPO/modules/apps/bash.nix { inherit config; };
        })
        {
          home.username = \"xdg-test\";
          home.homeDirectory = \"$test_home\";
          home.stateVersion = \"26.05\";
          xdg.enable = true;
          programs.bash.enableCompletion = false;
        }
      ];
    }; in h.config.home.file.\".bashrc\".source")

  run env -i HOME="$test_home" PATH="$PATH" HISTFILE="$test_home/legacy-history" \
    bash --noprofile --rcfile "$bashrc" -ic 'history -s xdg_history_probe; history -w'
  [ "$status" -eq 0 ]
  [ -f "$test_home/.local/state/bash/history" ]
  [[ "$(<"$test_home/.local/state/bash/history")" == *xdg_history_probe* ]]
  [ ! -e "$test_home/.bash_history" ]
  [ ! -e "$test_home/legacy-history" ]
}
