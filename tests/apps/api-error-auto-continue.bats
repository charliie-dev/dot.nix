#!/usr/bin/env bats

# Fixtures for the api-error-auto-continue agent hook
# (conf.d/agent-hooks/api_error_auto_continue.py); the cases live in
# tests/lib/api_error_auto_continue_test.py and run against a stub rex.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "api-error-auto-continue: retryable errors reach the Rex action; others type nothing" {
  run python3 -IS "$REPO/tests/lib/api_error_auto_continue_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
