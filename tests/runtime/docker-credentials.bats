#!/usr/bin/env bats
# ci-covers: modules/runtime/docker.nix modules/runtime/docker_credentials.py
# ci-platforms: linux darwin

# Fixtures for home.activation.dockerCredentials (modules/runtime/docker_credentials.py). Most
# cases run the program built from the home config; the write-failure and interruption cases
# import the module from the source tree and patch one function before main(). Linux builds
# bundle gnupg and pass; on macOS the pass cases skip when pass is not installed.

load "../lib/home-config"

DEDICATED_UID='Home Manager Docker Credentials <docker-credentials@localhost>'

setup_file() {
  require_home_config
  PROGRAM="$(build_home_package home-manager-docker-credentials)/bin/home-manager-docker-credentials"
  export PROGRAM
}

setup() {
  # Fixtures use the same python3 (and, on Linux, gnupg and pass) as the program.
  eval "$(grep '^export PATH=' "$PROGRAM")"
  # gpg-agent puts its sockets in GNUPGHOME; keep that path under the Unix socket length limit.
  ROOT="$(mktemp -d /tmp/docker-cred.XXXXXX)"
  HOME_DIR="$ROOT/home"
  DOCKER_DIR="$HOME_DIR/.config/docker"
  DOCKER_CONFIG="$DOCKER_DIR/config.json"
  GNUPG_HOME="$HOME_DIR/.local/share/gnupg"
  PASSWORD_STORE="$HOME_DIR/.local/share/password-store"
  mkdir -p "$HOME_DIR"
  common=(--docker-config "$DOCKER_CONFIG" --lock "$HOME_DIR/.config/.docker-config.lock")
  HELPER_ARGS=("${common[@]}" --store osxkeychain
    --credential-helper asia-east1-docker.pkg.dev=gcloud)
  PASS_ARGS=("${common[@]}" --store pass --credential-helper asia-east1-docker.pkg.dev=gcr
    --gnupg-home "$GNUPG_HOME" --password-store "$PASSWORD_STORE")
}

teardown() {
  for homedir in "$GNUPG_HOME" "$ROOT/other-gnupg"; do
    if [ -d "$homedir" ]; then
      gpgconf --homedir "$homedir" --kill all 2>/dev/null || :
    fi
  done
  rm -rf "$ROOT"
}

# Import the module, run $1 (Python statements that patch `module`), then call main() with the
# remaining arguments.
run_patched() {
  local patch="$1"
  shift
  run python3 -I -B -c '
import importlib.util, sys
spec = importlib.util.spec_from_file_location("docker_credentials", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
exec(sys.argv[2], {"module": module})
module.main(sys.argv[3:])
' "$REPO/modules/runtime/docker_credentials.py" "$patch" "$@"
}

assert_success() {
  [ "$status" -eq 0 ] || {
    echo "$output" >&2
    return 1
  }
}

require_pass() {
  command -v pass >/dev/null || skip "pass is not installed"
}

hash_of() {
  shasum -a 256 "$1" | awk '{print $1}'
}

# A Nix profile can put GNU stat ahead of BSD stat on macOS; pick the syntax per platform.
file_mode() {
  if [ "$(uname -s)" = Darwin ]; then
    /usr/bin/stat -f '%Lp' "$1"
  else
    stat -c '%a' "$1"
  fi
}

fingerprints_of() {
  GNUPGHOME="$1" gpg --batch --with-colons --list-keys "=$2" 2>/dev/null |
    awk -F: '$1 == "pub" { primary = 1 } $1 == "fpr" && primary { print $10; primary = 0 }'
}

dedicated_fingerprints() {
  fingerprints_of "$GNUPG_HOME" "$DEDICATED_UID"
}

# generate_key HOMEDIR UID EXPIRY [GPG OPTION...] prints the new primary fingerprint.
generate_key() {
  local homedir="$1" uid="$2" expiry="$3"
  shift 3
  mkdir -p "$homedir"
  chmod 700 "$homedir"
  GNUPGHOME="$homedir" gpg --batch --pinentry-mode loopback --passphrase '' \
    --default-new-key-algo 'ed25519/cert+cv25519/encr' "$@" \
    --quick-generate-key "$uid" default default "$expiry" 2>/dev/null
  fingerprints_of "$homedir" "$uid"
}

@test "credential-helper mode keeps unrelated settings and is idempotent" {
  run "$PROGRAM" "${HELPER_ARGS[@]}"
  assert_success
  jq -e '. == {"credsStore":"osxkeychain","credHelpers":{"asia-east1-docker.pkg.dev":"gcloud"}}' \
    "$DOCKER_CONFIG" >/dev/null
  [ "$(file_mode "$DOCKER_CONFIG")" = 600 ]
  [ ! -e "$GNUPG_HOME" ]
  [ ! -e "$PASSWORD_STORE" ]
  printf '%s\n' '{"credHelpers":{"registry.invalid":"other"},"currentContext":"colima","auths":{"registry.invalid":{}}}' >"$DOCKER_CONFIG"
  run "$PROGRAM" "${HELPER_ARGS[@]}"
  assert_success
  jq -e '
    .credsStore == "osxkeychain"
    and .credHelpers == {"asia-east1-docker.pkg.dev":"gcloud","registry.invalid":"other"}
    and .currentContext == "colima"
    and .auths == {"registry.invalid":{}}
  ' "$DOCKER_CONFIG" >/dev/null
  before="$(hash_of "$DOCKER_CONFIG")"
  run "$PROGRAM" "${HELPER_ARGS[@]}"
  assert_success
  [ "$(hash_of "$DOCKER_CONFIG")" = "$before" ]
}

@test "a conflicting credsStore or credential helper is refused without touching the file" {
  mkdir -p "$DOCKER_DIR"
  for document in '{"credsStore":"desktop"}' '{"credHelpers":{"asia-east1-docker.pkg.dev":"gcr"}}'; do
    printf '%s\n' "$document" >"$DOCKER_CONFIG"
    before="$(hash_of "$DOCKER_CONFIG")"
    run "$PROGRAM" "${HELPER_ARGS[@]}"
    [ "$status" -ne 0 ]
    [[ "$output" == *"conflicting"* ]]
    [ "$(hash_of "$DOCKER_CONFIG")" = "$before" ]
  done
}

@test "the Docker directory is tightened to 0700 and config.json to 0600" {
  for mode in 755 775; do
    rm -rf "$HOME_DIR/.config"
    mkdir -p "$DOCKER_DIR"
    chmod "$mode" "$DOCKER_DIR"
    printf '{}\n' >"$DOCKER_CONFIG"
    chmod 644 "$DOCKER_CONFIG"
    run "$PROGRAM" "${HELPER_ARGS[@]}"
    assert_success
    [ "$(file_mode "$DOCKER_DIR")" = 700 ]
    [ "$(file_mode "$DOCKER_CONFIG")" = 600 ]
  done
}

@test "a pristine pass bootstrap makes one passwordless key, reruns idempotently, reuses the key" {
  require_pass
  run "$PROGRAM" "${PASS_ARGS[@]}"
  assert_success
  jq -e '.credsStore == "pass" and .credHelpers["asia-east1-docker.pkg.dev"] == "gcr"' \
    "$DOCKER_CONFIG" >/dev/null
  [ "$(file_mode "$GNUPG_HOME")" = 700 ]
  # One ed25519 certify-only primary and one cv25519 encrypt-only subkey, neither expiring.
  structure="$(GNUPGHOME="$GNUPG_HOME" gpg --batch --with-colons --list-secret-keys "=$DEDICATED_UID" |
    awk -F: '$1 == "sec" || $1 == "ssb" { caps = $12; gsub(/[^a-z]/, "", caps); print $1, $4, caps, $7, $17 }')"
  [ "$structure" = "$(printf 'sec 22 c  ed25519\nssb 18 e  cv25519')" ]
  fingerprint="$(dedicated_fingerprints)"
  [ "$(cat "$PASSWORD_STORE/.gpg-id")" = "$fingerprint" ]
  # docker-credential-pass needs exactly this to work without a prompt.
  printf 'stored-secret\n' | PASSWORD_STORE_DIR="$PASSWORD_STORE" GNUPGHOME="$GNUPG_HOME" \
    pass insert -m docker-credential-helpers/fixture/user >/dev/null
  [ "$(PASSWORD_STORE_DIR="$PASSWORD_STORE" GNUPGHOME="$GNUPG_HOME" \
    pass show docker-credential-helpers/fixture/user)" = stored-secret ]
  before="$(hash_of "$DOCKER_CONFIG")"
  run "$PROGRAM" "${PASS_ARGS[@]}"
  assert_success
  [ "$(hash_of "$DOCKER_CONFIG")" = "$before" ]
  [ "$(dedicated_fingerprints)" = "$fingerprint" ]
  rm -rf "$PASSWORD_STORE"
  run "$PROGRAM" "${PASS_ARGS[@]}"
  assert_success
  [ "$(dedicated_fingerprints)" = "$fingerprint" ]
  [ "$(cat "$PASSWORD_STORE/.gpg-id")" = "$fingerprint" ]
}

@test "inline credentials are refused before GPG work; token-like registry names are accepted" {
  mkdir -p "$DOCKER_DIR"
  cases=(
    '{"auths":{"registry.invalid":{"username":"u","password":"SENTINEL_PRIVATE"}}}' # betterleaks:allow
    '{"auths":{"registry.invalid":{"auth":"SENTINEL_PRIVATE"}}}'
    '{"credsStore":"pass","auths":{"registry.invalid":{"identityToken":"SENTINEL_PRIVATE"}}}'
    '{"auths":{"registry.invalid":{"nested":[{"RefreshTOKEN":"SENTINEL_PRIVATE"}]}}}'
    '{"auths":{"/access-token":{"Password":"SENTINEL_PRIVATE"}}}' # betterleaks:allow
    '{"auths":{"registry.invalid":"SENTINEL_PRIVATE"}}'
  )
  for document in "${cases[@]}"; do
    printf '%s\n' "$document" >"$DOCKER_CONFIG"
    before="$(hash_of "$DOCKER_CONFIG")"
    run "$PROGRAM" "${PASS_ARGS[@]}"
    [ "$status" -ne 0 ]
    [ "$(hash_of "$DOCKER_CONFIG")" = "$before" ]
    [[ "$output" != *SENTINEL_PRIVATE* ]]
    [ ! -e "$GNUPG_HOME" ]
    [ ! -e "$PASSWORD_STORE" ]
  done
  printf '%s\n' '{"auths":{"https://index.docker.io/v1/":{"username":"u"},"/access-token":{},"/refresh-token":{}}}' >"$DOCKER_CONFIG"
  run "$PROGRAM" "${HELPER_ARGS[@]}"
  assert_success
  jq -e '.auths | keys == ["/access-token", "/refresh-token", "https://index.docker.io/v1/"]' \
    "$DOCKER_CONFIG" >/dev/null
}

@test "a nested encrypted entry without .gpg-id fails without making a key" {
  mkdir -p "$PASSWORD_STORE/docker-credential-helpers/cmVnaXN0cnk" "$DOCKER_DIR"
  printf fixture >"$PASSWORD_STORE/docker-credential-helpers/cmVnaXN0cnk/user.gpg"
  printf '{}\n' >"$DOCKER_CONFIG"
  before="$(hash_of "$DOCKER_CONFIG")"
  run "$PROGRAM" "${PASS_ARGS[@]}"
  [ "$status" -ne 0 ]
  [[ "$output" == *"encrypted entries but no .gpg-id"* ]]
  [ "$(hash_of "$DOCKER_CONFIG")" = "$before" ]
  [ ! -e "$PASSWORD_STORE/.gpg-id" ]
  [ -z "$(dedicated_fingerprints)" ]
}

@test "a .gpg-id naming an unusable key fails and is never re-initialised" {
  mkdir -p "$DOCKER_DIR" "$PASSWORD_STORE"
  printf '{}\n' >"$DOCKER_CONFIG"
  before="$(hash_of "$DOCKER_CONFIG")"
  other="$(generate_key "$ROOT/other-gnupg" 'Public only <public-only@localhost>' never)"
  mkdir -p "$GNUPG_HOME"
  chmod 700 "$GNUPG_HOME"
  GNUPGHOME="$ROOT/other-gnupg" gpg --batch --export "$other" |
    GNUPGHOME="$GNUPG_HOME" gpg --batch --import 2>/dev/null
  expired="$(generate_key "$GNUPG_HOME" 'Expired <expired@localhost>' 1d \
    --faked-system-time 20200101T000000)"
  for recipient in "$other" "$expired"; do
    printf '%s\n' "$recipient" >"$PASSWORD_STORE/.gpg-id"
    run "$PROGRAM" "${PASS_ARGS[@]}"
    [ "$status" -ne 0 ]
    [[ "$output" == *"pass store key $recipient cannot"* ]]
    [ "$(cat "$PASSWORD_STORE/.gpg-id")" = "$recipient" ]
    [ "$(hash_of "$DOCKER_CONFIG")" = "$before" ]
    [ -z "$(dedicated_fingerprints)" ]
  done
  # A disabled key still round-trips under --trust-model always, but pass cannot encrypt to it.
  disabled="$(generate_key "$GNUPG_HOME" "$DEDICATED_UID" never)"
  printf 'disable\nsave\n' | GNUPGHOME="$GNUPG_HOME" gpg --batch --command-fd 0 \
    --edit-key "$disabled" >/dev/null 2>&1
  printf '%s\n' "$disabled" >"$PASSWORD_STORE/.gpg-id"
  run "$PROGRAM" "${PASS_ARGS[@]}"
  [ "$status" -ne 0 ]
  [[ "$output" == *"pass store key $disabled cannot encrypt"* ]]
  [ "$(cat "$PASSWORD_STORE/.gpg-id")" = "$disabled" ]
  [ "$(hash_of "$DOCKER_CONFIG")" = "$before" ]
  [ "$(dedicated_fingerprints)" = "$disabled" ]
}

@test "a failed rename keeps the original config and leaves no temporary file" {
  mkdir -p "$DOCKER_DIR"
  printf '{"fixture":"unchanged"}\n' >"$DOCKER_CONFIG"
  before="$(hash_of "$DOCKER_CONFIG")"
  run_patched '
import errno
def refuse(*_):
    raise OSError(errno.ENOSPC, "No space left on device")
module.os.replace = refuse
' "${HELPER_ARGS[@]}"
  [ "$status" -ne 0 ]
  [[ "$output" == *"cannot write Docker config: No space left on device"* ]]
  [ "$(hash_of "$DOCKER_CONFIG")" = "$before" ]
  [ "$(ls -A "$DOCKER_DIR")" = config.json ]
}

@test "a bootstrap interrupted after key generation recovers on the next run" {
  require_pass
  run_patched '
def interrupted(_):
    raise SystemExit("interrupted before pass init")
module.init_pass_store = interrupted
' "${PASS_ARGS[@]}"
  [ "$status" -ne 0 ]
  [[ "$output" == *"interrupted before pass init"* ]]
  fingerprint="$(dedicated_fingerprints)"
  [ -n "$fingerprint" ]
  [ ! -e "$PASSWORD_STORE/.gpg-id" ]
  [ ! -e "$DOCKER_CONFIG" ]
  # The two-step bootstrap this replaced left a marker that blocked every later run.
  marker="$GNUPG_HOME/.home-manager-docker-bootstrap-in-progress"
  printf 'bootstrap-in-progress\n' >"$marker"
  run "$PROGRAM" "${PASS_ARGS[@]}"
  assert_success
  [ "$(dedicated_fingerprints)" = "$fingerprint" ]
  [ "$(cat "$PASSWORD_STORE/.gpg-id")" = "$fingerprint" ]
  [ ! -e "$marker" ]
  jq -e '.credsStore == "pass"' "$DOCKER_CONFIG" >/dev/null
}

@test "symlinked ~/.config, ~/.local and config.json work and the config link stays a link" {
  mkdir -p "$ROOT/config-target/docker" "$ROOT/local-target" "$ROOT/dotfiles"
  chmod 775 "$ROOT/config-target" "$ROOT/local-target"
  ln -s "$ROOT/config-target" "$HOME_DIR/.config"
  # ~/.local/share does not exist yet either.
  ln -s "$ROOT/local-target" "$HOME_DIR/.local"
  target="$ROOT/dotfiles/docker-config.json"
  printf '{"currentContext":"colima"}\n' >"$target"
  chmod 644 "$target"
  ln -s "$target" "$DOCKER_CONFIG"
  run "$PROGRAM" "${HELPER_ARGS[@]}"
  assert_success
  [ "$(readlink "$DOCKER_CONFIG")" = "$target" ]
  jq -e '.currentContext == "colima" and .credsStore == "osxkeychain"' "$target" >/dev/null
  [ "$(ls -A "$ROOT/dotfiles")" = docker-config.json ]
  require_pass
  printf '{"currentContext":"colima"}\n' >"$target"
  run "$PROGRAM" "${PASS_ARGS[@]}"
  assert_success
  [ "$(readlink "$DOCKER_CONFIG")" = "$target" ]
  jq -e '.currentContext == "colima" and .credsStore == "pass"' "$target" >/dev/null
  [ -s "$ROOT/local-target/share/password-store/.gpg-id" ]
}
