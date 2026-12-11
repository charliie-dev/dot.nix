#!/usr/bin/env bats

# Fixtures for the pr-review skill's Claude seat flow and group report (skills/pr-review/scripts/
# pr-review-cc-group-flow.py, pr-review-group-report.py); the cases live in
# tests/lib/pr_review_group_test.py.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "pr-review group: Claude seat plan and reducer, group report routing and cleanup" {
  run python3 -IS "$REPO/tests/lib/pr_review_group_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
