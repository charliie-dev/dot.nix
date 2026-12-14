"""Point ~/.config/docker/config.json at a credential helper during Home Manager activation.

Run by home.activation.dockerCredentials (modules/runtime/docker.nix). With --password-store it
first makes sure docker-credential-pass works: a passwordless GPG key with a fixed user ID and a
pass store initialised for it. Tests: tests/runtime/docker-credentials.bats.
"""

import argparse
import contextlib
import fcntl
import json
import os
import subprocess
import tempfile

UID = "Home Manager Docker Credentials <docker-credentials@localhost>"
# The GNUPGHOME is the user's real one, so name the algorithms instead of following gpg.conf.
GPG_ALGORITHMS = "ed25519/cert+cv25519/encr"
KEY_SPEC = ("default", "default", "never")  # algorithm, usage, expiry
NO_PASSPHRASE = ("--pinentry-mode", "loopback", "--passphrase", "")
# Written by the earlier two-step key generation; generation is one step now.
LEGACY_MARKER = ".home-manager-docker-bootstrap-in-progress"


def fail(message):
    raise SystemExit("docker credentials: " + message)


def is_secret_field(key, value):
    folded = key.casefold()
    named = folded in ("auth", "password") or folded.endswith("token")
    return named and value not in (None, "")


def has_inline_credentials(value):
    if isinstance(value, dict):
        return any(
            is_secret_field(key, child) or has_inline_credentials(child)
            for key, child in value.items()
        )
    if isinstance(value, list):
        return any(has_inline_credentials(child) for child in value)
    return False


def load_config(path, store, helpers):
    """Parse the Docker config and refuse what the merge must not touch."""
    try:
        with open(path, "rb") as handle:
            content = handle.read()
    except FileNotFoundError:
        return {}
    try:
        document = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError):
        fail("Docker config is not valid JSON")
    if not isinstance(document, dict):
        fail("Docker config must be a JSON object")
    current_store = document.get("credsStore")
    current_helpers = document.get("credHelpers")
    auths = document.get("auths", {})
    if current_store is not None and not isinstance(current_store, str):
        fail("Docker credsStore has an invalid type")
    if current_helpers is not None and (
        not isinstance(current_helpers, dict)
        or any(not isinstance(value, str) for value in current_helpers.values())
    ):
        fail("Docker credHelpers has an invalid type")
    if not isinstance(auths, dict) or any(
        not isinstance(entry, dict) for entry in auths.values()
    ):
        fail("Docker auths has an invalid type")
    # Registry names are keys of auths and may look like tokens; only the fields beneath count.
    if any(has_inline_credentials(entry) for entry in auths.values()):
        fail("inline Docker credentials (auth, password, *token) are not allowed")
    if current_store not in (None, "", store):
        fail("Docker config has a conflicting credsStore")
    for registry, helper in helpers.items():
        if (current_helpers or {}).get(registry, helper) != helper:
            fail("Docker config has a conflicting credential helper for " + registry)
    return document


def write_config(path, document, store, helpers):
    """Replace the config atomically; a symlinked config keeps its link and changes its target."""
    target = os.path.realpath(path)
    document["credsStore"] = store
    document["credHelpers"] = {**(document.get("credHelpers") or {}), **helpers}
    rendered = (json.dumps(document, indent=2, sort_keys=True) + "\n").encode()
    directory = os.path.dirname(target)
    fd, temporary = tempfile.mkstemp(
        prefix="." + os.path.basename(target) + ".", dir=directory
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
        directory_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except OSError as error:
        fail("cannot write Docker config: " + (error.strerror or str(error)))
    finally:
        if temporary is not None:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary)


def gpg(*arguments, input_data=None):
    return subprocess.run(
        ["gpg", "--batch", "--no-tty", *arguments],
        input=input_data,
        capture_output=True,
        check=False,
    )


def last_line(result):
    lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
    return lines[-1] if lines else "exit status " + str(result.returncode)


def find_key():
    """Return the primary fingerprint of the key with the dedicated user ID, if any."""
    result = gpg("--with-colons", "--list-keys", "=" + UID)
    if result.returncode != 0:
        return None
    fingerprints = []
    after_primary = False
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        fields = line.split(":")
        if fields[0] == "pub":
            after_primary = True
        elif fields[0] == "fpr" and after_primary and len(fields) > 9:
            fingerprints.append(fields[9])
            after_primary = False
    if len(fingerprints) > 1:
        fail("more than one GPG key has the user ID " + UID)
    return fingerprints[0] if fingerprints else None


def generate_key():
    algorithms = ["--default-new-key-algo", GPG_ALGORITHMS]
    result = gpg(*NO_PASSPHRASE, *algorithms, "--quick-generate-key", UID, *KEY_SPEC)
    if result.returncode != 0:
        fail("GPG key generation failed: " + last_line(result))


def verify_usable(recipients):
    """Encrypt and decrypt like pass does, with the configured trust model and no passphrase."""
    payload = b"home-manager docker credentials round trip\n"
    names = " ".join(recipients)
    encrypt = [
        "--quiet",
        "--yes",
        "--compress-algo=none",
        "--no-encrypt-to",
        "--encrypt",
    ]
    for recipient in recipients:
        encrypt += ["--recipient", recipient]
    encrypted = gpg(*encrypt, input_data=payload)
    if encrypted.returncode != 0:
        fail(f"pass store key {names} cannot encrypt: {last_line(encrypted)}")
    decrypted = gpg("--quiet", *NO_PASSPHRASE, "--decrypt", input_data=encrypted.stdout)
    if decrypted.returncode != 0 or decrypted.stdout != payload:
        reason = last_line(decrypted)
        fail(f"pass store key {names} cannot decrypt without a passphrase: {reason}")


def read_recipients(path):
    with open(path, encoding="utf-8") as handle:
        # pass drops everything after '#' and skips empty lines.
        recipients = [line.split("#", 1)[0].strip() for line in handle]
    recipients = [recipient for recipient in recipients if recipient]
    if not recipients:
        fail("password store .gpg-id names no recipient")
    return recipients


def has_encrypted_entries(store):
    return any(
        name.endswith(".gpg") for _, _, files in os.walk(store) for name in files
    )


def init_pass_store(fingerprint):
    result = subprocess.run(
        ["pass", "init", fingerprint], capture_output=True, check=False
    )
    if result.returncode != 0:
        fail("pass init failed: " + last_line(result))


def ensure_pass_store(gnupg_home, store):
    os.environ["GNUPGHOME"] = gnupg_home
    os.environ["PASSWORD_STORE_DIR"] = store
    os.makedirs(gnupg_home, mode=0o700, exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(os.path.join(gnupg_home, LEGACY_MARKER))
    gpg_id = os.path.join(store, ".gpg-id")
    if os.path.exists(gpg_id):
        # Whatever key the store names must keep working; never re-initialise it.
        verify_usable(read_recipients(gpg_id))
        return
    if has_encrypted_entries(store):
        fail(
            "password store has encrypted entries but no .gpg-id; a new key would orphan them"
        )
    # A run stopped after key generation left the key behind: find it by user ID and reuse it.
    fingerprint = find_key()
    if fingerprint is None:
        generate_key()
        fingerprint = find_key()
        if fingerprint is None:
            fail("generated GPG key cannot be found by its user ID")
    verify_usable([fingerprint])
    init_pass_store(fingerprint)


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--docker-config", required=True)
    parser.add_argument("--lock", required=True)
    parser.add_argument("--store", required=True, help="credsStore value")
    parser.add_argument(
        "--credential-helper",
        action="append",
        default=[],
        metavar="REGISTRY=HELPER",
        help="credHelpers entry to enforce (repeatable)",
    )
    parser.add_argument("--gnupg-home")
    parser.add_argument("--password-store")
    args = parser.parse_args(argv)
    if (args.gnupg_home is None) != (args.password_store is None):
        parser.error("--gnupg-home and --password-store go together")
    helpers = {}
    for entry in args.credential_helper:
        registry, separator, helper = entry.partition("=")
        if not separator or not registry or not helper:
            parser.error("--credential-helper takes REGISTRY=HELPER")
        helpers[registry] = helper
    args.helpers = helpers
    return args


def main(argv=None):
    args = parse_args(argv)
    os.umask(0o077)
    docker_directory = os.path.dirname(os.path.abspath(args.docker_config))
    os.makedirs(docker_directory, exist_ok=True)
    # linkGeneration may have made it 0755 for the cli-plugins links (modules/runtime/mise.nix).
    os.chmod(docker_directory, 0o700)
    os.makedirs(os.path.dirname(os.path.abspath(args.lock)), exist_ok=True)
    lock_fd = os.open(args.lock, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        # Refuse a config we will not merge before generating anything.
        load_config(args.docker_config, args.store, args.helpers)
        if args.password_store is not None:
            ensure_pass_store(args.gnupg_home, args.password_store)
        # Read again after the GPG work so a docker login meanwhile is kept.
        document = load_config(args.docker_config, args.store, args.helpers)
        write_config(args.docker_config, document, args.store, args.helpers)
    finally:
        os.close(lock_fd)


if __name__ == "__main__":
    main()
