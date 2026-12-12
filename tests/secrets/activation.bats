#!/usr/bin/env bats
# shellcheck disable=SC2016 # literal shell fragments are the assertions

REPO="$(cd "$BATS_TEST_DIRNAME/../.." && pwd)"

@test "security-sensitive activation ordering is synchronous SOPS then authorized keys then Docker" {
  grep -q 'home.activation.authorizedKeys = lib.hm.dag.entryAfter \[ "sops-nix-sync" \]' \
    "$REPO/modules/secrets/sops.nix"
  grep -q 'activation.dockerCredentials = lib.hm.dag.entryAfter \[ "authorizedKeys" \]' \
    "$REPO/modules/runtime/docker.nix"
}
