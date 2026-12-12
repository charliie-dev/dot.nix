#!/usr/bin/env bats

# Fixtures for the code-search-root-gate agent hook (conf.d/agent-hooks/code_search_root_gate.py);
# the cases live in tests/lib/code_search_root_gate_test.py.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "code-search-root-gate: unbounded searches of history roots are denied" {
  run python3 -IS "$REPO/tests/lib/code_search_root_gate_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
