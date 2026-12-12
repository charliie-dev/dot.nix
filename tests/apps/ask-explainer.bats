#!/usr/bin/env bats

# Fixtures for the ask-explainer agent hook (conf.d/agent-hooks/ask_explainer.py); the cases live in
# tests/lib/ask_explainer_test.py and run against a stub claude.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "ask-explainer: asks get a reading; other output passes through" {
  run python3 -IS "$REPO/tests/lib/ask_explainer_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
