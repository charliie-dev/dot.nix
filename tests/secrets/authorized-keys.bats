#!/usr/bin/env bats
# ci-covers: modules/secrets/sops.nix modules/secrets/authorized_keys.py
# Runs authorized_keys.py straight from the repo against a fake home. Hosts without the SSH
# baseline get no manager call at all; tests/secrets/ssh-secret-split.bats checks that per host.

load "../lib/home-config"

setup() {
  bats_require_minimum_version 1.5.0
  MANAGER="$REPO/modules/secrets/authorized_keys.py"
  HOME_DIR="$BATS_TEST_TMPDIR/home"
  SSH_DIR="$HOME_DIR/.ssh"
  AUTH="$SSH_DIR/authorized_keys"
  mkdir -m 0700 "$HOME_DIR"
  ssh-keygen -q -t ed25519 -N '' -C 'login' -f "$BATS_TEST_TMPDIR/login"
  ssh-keygen -q -t ed25519 -N '' -C 'other' -f "$BATS_TEST_TMPDIR/other"
  KEY_FILE="$BATS_TEST_TMPDIR/login.pub"
  KEY=$(cut -d' ' -f1,2 "$KEY_FILE")
  OTHER=$(cut -d' ' -f1,2 "$BATS_TEST_TMPDIR/other.pub")
}

manage() {
  python3 -I "$MANAGER" --key "$KEY_FILE" --authorized "$AUTH" "$@"
}

mode_of() {
  python3 -c 'import os, sys; print(format(os.stat(sys.argv[1]).st_mode & 0o777, "o"))' "$1"
}

count_key() {
  grep -cFx "$KEY" "$AUTH" || true
}

@test "creates ~/.ssh and authorized_keys privately even under a loose umask" {
  run bash -c 'umask 002; exec "$@"' _ python3 -I "$MANAGER" --key "$KEY_FILE" --authorized "$AUTH"
  [ "$status" -eq 0 ]
  [ "$(mode_of "$SSH_DIR")" = 700 ]
  [ "$(mode_of "$AUTH")" = 600 ]
  [ "$(cat "$AUTH")" = "$KEY" ]
}

@test "appends once, keeps other lines, completes a missing newline and leaves a no-op untouched" {
  mkdir -m 0700 "$SSH_DIR"
  printf '%s google\n# Added by Google\n%s no-newline' "$OTHER" "$OTHER" > "$AUTH"
  chmod 0600 "$AUTH"
  before=$(head -n 3 "$AUTH")

  run manage
  [ "$status" -eq 0 ]
  [ "$output" = "authorized-keys: appended" ]
  [ "$(head -n 3 "$AUTH")" = "$before" ]
  [ "$(sed -n 4p "$AUTH")" = "$KEY" ]
  [ "$(count_key)" -eq 1 ]

  snapshot=$(ls -li "$AUTH"; cksum < "$AUTH")
  run manage
  [ "$status" -eq 0 ]
  [ "$output" = "authorized-keys: present" ]
  [ "$(ls -li "$AUTH"; cksum < "$AUTH")" = "$snapshot" ]
}

@test "only an unrestricted line with the same key counts as present" {
  blob=${KEY#ssh-ed25519 }
  mkdir -m 0700 "$SSH_DIR"
  for line in \
    "command=\"/bin/false\" $KEY" \
    "from=\"10.0.0.1\" $KEY" \
    "restrict $KEY" \
    "cert-authority $KEY" \
    "ssh-ed25519-cert-v01@openssh.com $blob" \
    "x$KEY" \
    "# $KEY" \
    "$OTHER" \
    "$KEY"$'\r'; do
    printf '%s\n' "$line" > "$AUTH"
    chmod 0600 "$AUTH"
    run manage
    [ "$status" -eq 0 ] || { echo "line: $line"; false; }
    [ "$output" = "authorized-keys: appended" ] || { echo "line: $line"; false; }
  done

  for line in "$KEY" "  $KEY trailing comment" $'\t'"$KEY"; do
    printf '%s\n' "$line" > "$AUTH"
    run manage
    [ "$output" = "authorized-keys: present" ] || { echo "line: $line"; false; }
  done
}

@test "refuses paths sshd StrictModes would ignore and leaves them unchanged" {
  mkdir -m 0700 "$SSH_DIR"
  printf '%s\n' "$OTHER" > "$AUTH"
  chmod 0620 "$AUTH"
  run manage
  [ "$status" -ne 0 ]
  [[ "$output" == *"StrictModes would reject $AUTH"* ]]
  [ "$(count_key)" -eq 0 ]

  chmod 0600 "$AUTH"
  chmod 0770 "$SSH_DIR"
  run manage
  [ "$status" -ne 0 ]
  [[ "$output" == *"StrictModes would reject $SSH_DIR"* ]]
  [ "$(count_key)" -eq 0 ]
}

@test "a file replaced by rename during the append fails instead of reporting success" {
  mkdir -m 0700 "$SSH_DIR"
  printf '%s\n' "$OTHER" > "$AUTH"
  printf '%s replacement\n' "$OTHER" > "$BATS_TEST_TMPDIR/replacement"
  run python3 -I - "$MANAGER" "$KEY_FILE" "$AUTH" "$BATS_TEST_TMPDIR/replacement" <<'PY'
import os, runpy, sys
manager, key, auth, replacement = sys.argv[1:]
real_write = os.write
def write_then_replace(fd, data):
    written = real_write(fd, data)
    os.replace(replacement, auth)  # a guest agent rewriting the file by rename
    return written
os.write = write_then_replace
sys.argv = [manager, "--key", key, "--authorized", auth]
runpy.run_path(manager, run_name="__main__")
PY
  [ "$status" -ne 0 ]
  [[ "$output" == *"was replaced while the key was appended"* ]]
  [ "$(cat "$AUTH")" = "$OTHER replacement" ]
}

@test "warns when the decrypted key differs from the key in Nix but still installs it" {
  run manage --decrypted "$BATS_TEST_TMPDIR/other.pub"
  [ "$status" -eq 0 ]
  [[ "$output" == *"differs from the key in Nix"* ]]
  [ "$(count_key)" -eq 1 ]

  run manage --decrypted "$KEY_FILE"
  [ "$status" -eq 0 ]
  [[ "$output" != *"differs"* ]]
}

@test "activation runs the manager behind the dry-run wrapper with the key from Nix" {
  require_home_config
  # Home Manager's `run` helper replaces the deprecated $DRY_RUN_CMD; both skip execution
  # under `home-manager switch --dry-run`.
  data="$(nix eval --raw --impure --expr \
    "(builtins.getFlake \"git+file://$REPO\").homeConfigurations.\"$(home_config_name)\".config.home.activation.authorizedKeys.data")"
  grep -Eq '^[[:space:]]*(\$DRY_RUN_CMD|run) /nix/store/[^[:space:]]*/bin/manage-authorized-keys([[:space:]]|$)' <<<"$data"
  manager=$(build_home_package manage-authorized-keys)
  key_file=$(sed -n 's/.*--key \(\/nix\/store\/[^ ]*\).*/\1/p' "$manager/bin/manage-authorized-keys")
  [ -n "$key_file" ]
  ssh-keygen -lf "$key_file"
}
