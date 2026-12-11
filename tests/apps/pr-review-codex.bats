#!/usr/bin/env bats

# Fixtures for the pr-review skill's optional Codex seats (skills/pr-review/scripts/
# pr-review-codex-set.mjs); the cases live in tests/lib/pr_review_codex_test.py and run against a
# stub codex on PATH.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "pr-review codex: optional seat, per-call overrides, parsers and target mapping" {
  run python3 -IS "$REPO/tests/lib/pr_review_codex_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
