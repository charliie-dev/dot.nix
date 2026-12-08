#!/usr/bin/env bats

# Fixtures for the pr-review skill's target preparation (skills/pr-review/scripts/
# pr-review-targets.py, pr-review-profile.py); the cases live in tests/lib/pr_review_targets_test.py
# and run against throwaway git repositories.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "pr-review targets: PR, merged range and local kinds, dispatch gate, seats and the worktree guard" {
  run python3 -IS "$REPO/tests/lib/pr_review_targets_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
