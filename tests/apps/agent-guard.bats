#!/usr/bin/env bats

setup_file() {
  export REPO
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
  export AGENT_GUARD_TEST_ROOT
  # Outside /tmp/claude*: the agent rm treats that tree as scratch and deletes for real.
  mkdir -p "${XDG_CACHE_HOME:-$HOME/.cache}"
  AGENT_GUARD_TEST_ROOT=$(mktemp -d "${XDG_CACHE_HOME:-$HOME/.cache}/agent-guard-tests.XXXXXX")
  AGENT_GUARD_TEST_ROOT=$(cd "$AGENT_GUARD_TEST_ROOT" && pwd -P)
  export AGENT_GUARD_TEST_BUNDLE
  AGENT_GUARD_TEST_BUNDLE=$(nix build --no-link --print-out-paths --impure --file "$REPO/tests/fixtures/agent-guard/module.nix")
}

teardown_file() {
  [[ -n "$AGENT_GUARD_TEST_ROOT" && "$AGENT_GUARD_TEST_ROOT" == */agent-guard-tests.* ]] || return 1
  /bin/rm -rf -- "$AGENT_GUARD_TEST_ROOT"
}

setup() {
  bats_require_minimum_version 1.5.0
}

check() {
  "$AGENT_GUARD_TEST_BUNDLE/python/bin/python3" -IS "$REPO/tests/lib/agent_guard.py" "$1" -v
}

@test "prod writes over ssh, copies, arguments and MCP ask; reads pass" {
  check Prod
}

@test "cloud and infrastructure mutations ask; reads pass" {
  check Cloud
}

@test "package runners and new installs ask; lockfile restores pass" {
  check Installers
}

@test "credential paths and token commands ask" {
  check Credentials
}

@test "git discards are snapshotted, forced worktree removal is denied" {
  check Git
}

@test "writes to Claude settings and hook switches ask, however the shell spells them" {
  check Switches
}

@test "any mention of imp-permit or its permits directory asks" {
  check ImpPermit
}

@test "missing targets and malformed input ask; unparseable syntax is left to Bashka" {
  check Failures
}

@test "agent rm moves recursive removals to the Trash and never deletes on failure" {
  check Rm
}

@test "session start prepends the agent rm directory through CLAUDE_ENV_FILE" {
  check SessionStart
}
