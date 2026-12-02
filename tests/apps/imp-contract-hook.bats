#!/usr/bin/env bats

# Fixtures for the imp-contract agent hook (conf.d/agent-hooks/imp_contract.py); the cases
# live in tests/lib/imp_contract_hook.py and run against a stub mise.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "imp-contract hook: reminders, pending, Stop receipts, loop guard and failure release" {
  run python3 -IS "$REPO/tests/lib/imp_contract_hook.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
