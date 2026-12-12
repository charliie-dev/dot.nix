#!/usr/bin/env bats

load "../lib/home-config"

setup() {
  bats_require_minimum_version 1.5.0
  require_home_config
}

@test "configured bash startup builds with runtime mise completion" {
  run --separate-stderr nix build --no-link --print-out-paths --impure --expr \
    "let f = builtins.getFlake \"path:$REPO\"; in f.homeConfigurations.\"$(home_config_name)\".config.home.file.\".bashrc\".source"
  [ "$status" -eq 0 ]
  bashrc="$output"
  [ -f "$bashrc" ]
  grep -Fq 'activate bash' "$bashrc"
  grep -Fq 'bash-completion/completions/mise.bash' "$bashrc"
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
