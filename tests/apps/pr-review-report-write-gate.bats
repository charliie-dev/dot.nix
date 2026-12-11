#!/usr/bin/env bats

# Fixtures for the pr-review report write gate (conf.d/agent-hooks/pr_review_report_write_gate.py);
# the cases live in tests/lib/pr_review_report_write_gate_test.py.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "pr-review report write gate: finals denied, drafts only at canonical places" {
  run python3 -IS "$REPO/tests/lib/pr_review_report_write_gate_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
