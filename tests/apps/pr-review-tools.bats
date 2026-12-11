#!/usr/bin/env bats

# Fixtures for the pr-review skill's shell helpers (skills/pr-review/scripts/
# sem-pr-blast-radius.sh, poll-liveness.sh); the cases live in tests/lib/pr_review_tools_test.py
# and run against stub sem, pgrep, kill and pkill.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "pr-review tools: sem blast radius and the three-signal liveness poll" {
  run python3 -IS "$REPO/tests/lib/pr_review_tools_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
