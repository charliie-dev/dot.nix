#!/usr/bin/env bats

# Fixtures for the pr-review skill's optional Gemini seats (skills/pr-review/scripts/
# pr-review-gemini.py); the cases live in tests/lib/pr_review_gemini_test.py and run against a stub
# gemini CLI, so the real CLI's behaviour is not covered here.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "pr-review gemini: optional seat, headless call shape and output collection" {
  run python3 -IS "$REPO/tests/lib/pr_review_gemini_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
