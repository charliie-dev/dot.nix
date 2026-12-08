#!/usr/bin/env bats

# Fixtures for the pr-review skill's report publisher (skills/pr-review/scripts/
# pr-review-report-projection.py); the cases live in tests/lib/pr_review_projection_test.py, which
# re-runs itself under `uv run --with markdown-it-py` when that package is not importable.

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "pr-review projection: schema 1-3 validation and atomic pair publish under XDG state" {
  run python3 -IS "$REPO/tests/lib/pr_review_projection_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
