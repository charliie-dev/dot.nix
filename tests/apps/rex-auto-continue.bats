#!/usr/bin/env bats
# ci-covers: modules/apps/rex/* tests/lib/rex_auto_continue_test.py

# Fixtures for the agent_auto_continue actions in modules/apps/rex/init.lua; the cases live in
# tests/lib/rex_auto_continue_test.py and load init.lua into Lua with a mock rex global.
# Needs a Lua 5.4 interpreter: REX_TEST_LUA, or lua on PATH
# (REX_TEST_LUA="$(nix shell nixpkgs#lua5_4 -c sh -c 'command -v lua')").

setup() {
  bats_require_minimum_version 1.5.0
  REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"
}

@test "rex auto-continue: per-session cap; send only to the same idle foreground agent" {
  # The cases run Lua with a PATH-only environment, where a mise shim cannot resolve its
  # version; hand them the real interpreter instead.
  if [ -z "${REX_TEST_LUA:-}" ]; then
    REX_TEST_LUA="$(mise which lua 2>/dev/null)" || REX_TEST_LUA=""
    if [ -z "$REX_TEST_LUA" ]; then
      while IFS= read -r candidate; do
        case "$candidate" in */mise/shims/*) ;; *) REX_TEST_LUA="$candidate"; break ;; esac
      done < <(type -ap lua)
    fi
    [ -n "$REX_TEST_LUA" ] || skip "no Lua interpreter (set REX_TEST_LUA or activate lua in mise)"
    export REX_TEST_LUA
  fi
  run python3 -IS "$REPO/tests/lib/rex_auto_continue_test.py"
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  # unittest ends a fully passing run with a bare "OK" line.
  [ "${lines[${#lines[@]}-1]}" = "OK" ]
}
