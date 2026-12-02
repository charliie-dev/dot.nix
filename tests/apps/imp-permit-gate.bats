#!/usr/bin/env bats

# Fixtures for the imp-permit-gate agent hook and the imp-permit command
# (conf.d/agent-hooks/imp_permit_gate.py, imp_permit.py); the cases live in
# tests/lib/imp_permit_gate_test.py and run against a stub mise.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "imp-permit-gate: weakening needs a one-time permit; undecidable edits are denied" {
  run python3 -IS "$REPO/tests/lib/imp_permit_gate_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
