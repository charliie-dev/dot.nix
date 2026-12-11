#!/usr/bin/env bats

# Fixtures for the session-limit-nudge and model-drift-watch agent hooks; the cases live in
# tests/lib/usage_nudges_test.py.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "usage nudges: 5-hour usage reminder and first-seen model id" {
  run python3 -IS "$REPO/tests/lib/usage_nudges_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
