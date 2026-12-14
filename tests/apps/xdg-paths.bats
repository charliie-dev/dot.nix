#!/usr/bin/env bats
# ci-covers: modules/apps/bash.nix modules/apps/mise.nix modules/runtime/mise.nix modules/runtime/binary-stubs.nix
# mise.nix reads the sourced completion path from the stub's generatedAssets, so the two cannot
# drift; what eval cannot check is whether the generated .bashrc still parses.

load "../lib/home-config"

setup() {
  bats_require_minimum_version 1.5.0
  require_home_config
}

# Evaluates the generated text instead of building .bashrc: the build realises every package the
# file names, a from-source Determinate Nix closure among them, which took 10 minutes in CI.
@test "configured bash startup parses" {
  bashrc="$BATS_TEST_TMPDIR/bashrc"
  nix eval --raw --impure --expr \
    "(builtins.getFlake \"path:$REPO\").homeConfigurations.\"$(home_config_name)\".config.home.file.\".bashrc\".source.text" \
    > "$bashrc"
  grep -Fq 'activate bash' "$bashrc"
  run env -u BASH_ENV bash --noprofile --norc -n "$bashrc"
  [ "$status" -eq 0 ]
}
