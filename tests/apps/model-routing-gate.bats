#!/usr/bin/env bats

# Fixtures for the model-routing-gate agent hook (conf.d/agent-hooks/model_routing_gate.py);
# the cases live in tests/lib/model_routing_gate_test.py.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "model-routing-gate: Agent and Workflow calls must name a model" {
  run python3 -IS "$REPO/tests/lib/model_routing_gate_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
