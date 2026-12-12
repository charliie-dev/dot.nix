#!/usr/bin/env bats

# Fixtures for the always-on-size-gate agent hook (conf.d/agent-hooks/always_on_size_gate.py);
# the cases live in tests/lib/always_on_size_gate_test.py.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "always-on-size-gate: growth needs a new suppress reason" {
  run python3 -IS "$REPO/tests/lib/always_on_size_gate_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
