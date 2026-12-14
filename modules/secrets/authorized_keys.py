"""Make sure the login public key is in ~/.ssh/authorized_keys, appending it if missing.

The key itself is written in Nix (modules/secrets/sops.nix). This program only appends: it never
rewrites the file, so lines added by others (a cloud guest agent, cloud-init, the user) stay as
they are, and a crash can at worst leave one partial line that the next run completes.
"""

import argparse
import os
import stat
import sys


def fail(message):
    raise SystemExit(f"authorized-keys: {message}")


def key_fields(line):
    """The first two fields, split on space and tab as sshd does, or None."""
    fields = [f for f in line.replace(b"\t", b" ").split(b" ") if f]
    return tuple(fields[:2]) if len(fields) >= 2 else None


def present(data, key):
    # A line with an options prefix (from=, command=, restrict, cert-authority) is not the
    # unrestricted entry we need, so it does not count. A CR glued to the blob does not match
    # either, which is right: sshd cannot decode that blob.
    return any(key_fields(line) == key for line in data.split(b"\n"))


def check_strict_modes(path):
    # sshd's StrictModes ignores authorized_keys when it, ~/.ssh or ~ is writable by group or
    # others, or owned by someone other than the user or root. Say so instead of appending to a
    # file sshd will not read.
    st = os.stat(path)
    if st.st_uid not in (os.getuid(), 0) or stat.S_IMODE(st.st_mode) & 0o022:
        fail(
            f"sshd StrictModes would reject {path} (owner {st.st_uid}, mode {stat.S_IMODE(st.st_mode):o})"
        )


def read(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return b""
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            fail(f"{path} is not a regular file")
        return handle.read()


def ensure(authorized, key):
    ssh_dir = os.path.dirname(authorized)
    os.makedirs(ssh_dir, mode=0o700, exist_ok=True)
    check_strict_modes(os.path.dirname(ssh_dir))
    check_strict_modes(ssh_dir)
    if os.path.lexists(authorized):
        check_strict_modes(authorized)

    data = read(authorized)
    if present(data, key):
        return "present"

    record = b" ".join(key) + b"\n"
    if data and not data.endswith(b"\n"):
        record = b"\n" + record
    fd = os.open(
        authorized, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            fail(f"{authorized} is not a regular file")
        if os.write(fd, record) != len(record):
            fail(f"short write to {authorized}")
        os.fsync(fd)
    finally:
        os.close(fd)

    # Reopen by path: a guest agent that replaced the file by rename after our open would hide
    # the loss from a reread through the same descriptor.
    if not present(read(authorized), key):
        fail(
            f"{authorized} was replaced while the key was appended; run home-manager switch again"
        )
    return "appended"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--key", required=True, help="file holding the public key line")
    parser.add_argument("--authorized", required=True)
    parser.add_argument(
        "--decrypted", help="sops-decrypted public key to compare against --key"
    )
    args = parser.parse_args()

    with open(args.key, "rb") as handle:
        key = key_fields(handle.read().strip())
    if key is None or key[0] != b"ssh-ed25519":
        fail(f"{args.key} does not hold an ssh-ed25519 public key")

    if args.decrypted and os.path.exists(args.decrypted):
        with open(args.decrypted, "rb") as handle:
            if key_fields(handle.read().strip()) != key:
                print(
                    f"authorized-keys: warning: {args.decrypted} differs from the key in Nix; "
                    "finish the key rotation in modules/secrets/sops.nix",
                    file=sys.stderr,
                )

    print(f"authorized-keys: {ensure(args.authorized, key)}")


if __name__ == "__main__":
    main()
