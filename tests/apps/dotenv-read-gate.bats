#!/usr/bin/env bats

# Fixtures for the dotenv-read-gate agent hook (conf.d/agent-hooks/dotenv_read_gate.py);
# the cases live in tests/lib/dotenv_read_gate_test.py.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "dotenv-read-gate: secret .env files stay out of Read and Bash output" {
  run python3 -IS "$REPO/tests/lib/dotenv_read_gate_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
