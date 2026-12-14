#!/usr/bin/env bats
# ci-covers: conf.d/git-hooks/* modules/runtime/main-pre-push.nix tests/lib/main_pre_push_test.py

# Fixtures for the main-pre-push git hook (conf.d/git-hooks/main_pre_push.py); the cases
# live in tests/lib/main_pre_push_test.py.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "main-pre-push: main moves only by merges or from a configured sync remote" {
  run python3 -IS "$REPO/tests/lib/main_pre_push_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
