# Copyright (C) MMVIII - MMXXVI Execute Software.  All rights reserved.
"""POSIX host boundary for Djinn notes. Invoke with python3 -I from a trusted kit."""

import argparse
from contextlib import contextmanager
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import warnings

try:
    from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.x25519 import (
        X25519PrivateKey, X25519PublicKey,
    )
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
except ImportError:
    sys.exit("djinn notes: install cryptography >= 41 for the isolated Python interpreter")


KEY_MAGIC = b"DJINNK01"
KEY_SIZE = 84
OBJECT_MAGIC = b"\x89DJN\r\n\x1a\x01"
HEADER = struct.Struct(">8s32s12s12s")
LENGTHS = struct.Struct(">HI")
TAG_BYTES = 16
BLOCK = 4096
MAX_OBJECT = (10_000_000 // BLOCK) * BLOCK
OBJECT_ID = re.compile("[0-9a-f]{64}")
OBJECTS = Path(".execute/djinn-runtime/warehouse/objects")


class Refused(Exception):
    """Only fixed, public diagnostics belong here."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "djinn notes: invalid arguments\n")


def arguments():
    parser = Parser(prog="djinn notes", allow_abbrev=False)
    parser.add_argument("project", type=Path)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("init", "seal", "list", "open"):
        command = commands.add_parser(action, allow_abbrev=False)
        command.add_argument("--key", type=Path, required=True)
        command.add_argument("--passphrase-stdin", action="store_true")
        if action == "seal":
            command.add_argument("source", type=Path)
        if action == "open":
            command.add_argument("identifier")
            command.add_argument("--out", type=Path, required=True)
    return parser.parse_args()


def passphrase(args):
    if args.passphrase_stdin:
        if sys.stdin.isatty():
            raise Refused("--passphrase-stdin requires a pipe or redirected input")
        phrase = sys.stdin.buffer.readline(1027).removesuffix(b"\n").removesuffix(b"\r")
        text = phrase.decode("utf-8")
    else:
        # getpass normally falls back to echoed input when there is no controlling terminal.
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            text = getpass.getpass("Djinn notes passphrase: ")
            if args.action == "init" and text != getpass.getpass("Confirm passphrase: "):
                raise Refused("passphrases did not match")
        phrase = text.encode("utf-8")
    if len(text) < 12 or len(phrase) > 1024:
        raise Refused("use at least 12 characters and at most 1024 UTF-8 bytes")
    return phrase


def check_external(directory):
    try:
        os.stat(".git", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    raise Refused("private files must stay outside Git working trees")


@contextmanager
def directory_fd(path, *, external=False, create_from=None, allow_missing=False):
    """Pin each directory before using it. Never follow a symlink in any component."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        current = Path("/")
        for part in path.parts[1:]:
            current /= part
            if create_from is not None and current.is_relative_to(create_from):
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not allow_missing:
                    raise
                yield None
                return
            os.close(fd)
            fd = child
            if external:
                check_external(fd)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def external_parent(project, path, *, key=False, create=False):
    absolute = Path("/" + os.path.abspath(path).lstrip("/"))
    if absolute.is_relative_to(project) or path.name in ("", ".", ".."):
        raise Refused("keys, sources and decrypted output must stay outside the project")
    create_from = absolute.parent if create else None
    with directory_fd(absolute.parent, external=True, create_from=create_from) as fd:
        if key:
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise Refused("the local key directory must be owned by you with mode 0700")
        yield fd


def read_file(directory, name, limit, *, key=False):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise Refused("expected a single regular file within the size limit")
        if key and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600):
            raise Refused("the local key must be owned by you with mode 0600")
        data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise Refused("file changed during read")
        return data


def write_new(directory, name, data):
    """Publish a complete file with a no-replace link in the same pinned directory."""
    flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL
    scratch = "." + os.urandom(16).hex()
    fd = os.open(scratch, flags, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(fd, 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(fd)
        os.link(scratch, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
    finally:
        os.unlink(scratch, dir_fd=directory)
    os.fsync(directory)


def wrapping_cipher(phrase, salt):
    kdf = Scrypt(salt=salt, length=32, n=2**17, r=8, p=1)
    return ChaCha20Poly1305(kdf.derive(phrase))


def local_key(args):
    create = args.action == "init"
    with external_parent(args.project, args.key, key=True, create=create) as parent:
        if create:
            salt, nonce = os.urandom(16), os.urandom(12)
            header = KEY_MAGIC + salt + nonce
            cipher = wrapping_cipher(passphrase(args), salt)
            raw = X25519PrivateKey.generate().private_bytes_raw()
            write_new(parent, args.key.name, header + cipher.encrypt(nonce, raw, header))
            return None
        data = read_file(parent, args.key.name, KEY_SIZE, key=True)
        if len(data) != KEY_SIZE or not data.startswith(KEY_MAGIC):
            raise Refused("invalid local key file")
        cipher = wrapping_cipher(passphrase(args), data[8:24])
        raw = cipher.decrypt(data[24:36], data[36:], data[:36])
        return X25519PrivateKey.from_private_bytes(raw)


def derive(secret, header, label):
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=header,
        info=b"djinn/notes/v1/" + label,
    ).derive(secret)


def inner_cipher(private, header):
    # Recipient-only authentication. A public-key holder could produce the outer layer alone.
    return ChaCha20Poly1305(derive(private.private_bytes_raw(), header, b"inner"))


def seal(private, title, body):
    ephemeral = X25519PrivateKey.generate()
    shared = ephemeral.exchange(private.public_key())
    outer_nonce, inner_nonce = os.urandom(12), os.urandom(12)
    header = HEADER.pack(
        OBJECT_MAGIC, ephemeral.public_key().public_bytes_raw(), outer_nonce, inner_nonce,
    )
    payload = LENGTHS.pack(len(title), len(body)) + title + body
    size = HEADER.size + 2 * TAG_BYTES + len(payload)
    payload += bytes(-size % BLOCK)
    inner = inner_cipher(private, header).encrypt(inner_nonce, payload, header)
    outer = AESGCM(derive(shared, header, b"outer"))
    return header + outer.encrypt(outer_nonce, inner, header)


def open_note(private, directory, identifier):
    if not OBJECT_ID.fullmatch(identifier):
        raise Refused("expected a lowercase 64-digit hexadecimal ID")
    blob = read_file(directory, identifier, MAX_OBJECT)
    if (not blob.startswith(OBJECT_MAGIC) or len(blob) % BLOCK
            or hashlib.sha256(blob).hexdigest() != identifier):
        raise Refused("invalid note object")
    header = blob[:HEADER.size]
    _, ephemeral, outer_nonce, inner_nonce = HEADER.unpack(header)
    shared = private.exchange(X25519PublicKey.from_public_bytes(ephemeral))
    outer = AESGCM(derive(shared, header, b"outer"))
    inner = outer.decrypt(outer_nonce, blob[HEADER.size:], header)
    payload = inner_cipher(private, header).decrypt(inner_nonce, inner, header)
    title_size, body_size = LENGTHS.unpack_from(payload)
    at = LENGTHS.size + title_size
    end = at + body_size
    if (not 1 <= title_size <= 255 or not 0 <= len(payload) - end < BLOCK
            or any(payload[end:])):
        raise Refused("invalid note contents")
    title = payload[LENGTHS.size:at].decode("utf-8")
    return title, payload[at:end]


def check_source(title, body):
    # The trusted bundle passes its own resolved path through runpy. No PATH
    # search, working-tree provider, plaintext file, policy override or shell.
    tool = globals().get("DJINN")
    if not tool:
        raise Refused("run notes through the installed Djinn command")
    result = subprocess.run(
        [tool, "audit", "--stdin"], input=title + b"\n" + body, cwd="/",
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    if result.returncode:
        raise Refused("credential found or scan incomplete, refused to seal the note")


def main():
    args = arguments()
    args.project = Path(os.path.abspath(args.project))
    with directory_fd(args.project / ".execute"):
        pass
    private = local_key(args)
    if args.action == "init":
        print("Created local notes key.")
        return
    if args.action == "seal":
        title = args.source.name.encode("utf-8")
        if not 1 <= len(title) <= 255:
            raise Refused("expected a UTF-8 basename of 1 to 255 bytes")
        limit = MAX_OBJECT - HEADER.size - 2 * TAG_BYTES - LENGTHS.size - len(title)
        with external_parent(args.project, args.source) as parent:
            body = read_file(parent, args.source.name, limit)
        check_source(title, body)
        blob = seal(private, title, body)
        identifier = hashlib.sha256(blob).hexdigest()
        start = args.project / ".execute/djinn-runtime"
        with directory_fd(args.project / OBJECTS, create_from=start) as directory:
            write_new(directory, identifier, blob)
        print(identifier)
        return
    with directory_fd(args.project / OBJECTS, allow_missing=args.action == "list") as directory:
        if directory is None:
            return
        if args.action == "list":
            for identifier in sorted(os.listdir(directory)):
                title, _ = open_note(private, directory, identifier)
                print(identifier, json.dumps(title, ensure_ascii=True), sep="\t")
        else:
            _, body = open_note(private, directory, args.identifier)
            with external_parent(args.project, args.out) as parent:
                write_new(parent, args.out.name, body)
            print("Opened note.")


if __name__ == "__main__":
    try:
        main()
    except Refused as error:
        sys.exit(f"djinn notes: {error}")
    except (InvalidTag, ValueError, struct.error):
        sys.exit("djinn notes: invalid key, passphrase or note")
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        sys.exit("djinn notes: secure passphrase input unavailable or interrupted")
    except FileExistsError:
        sys.exit("djinn notes: refusing to overwrite an existing file")
    except (OSError, UnsupportedAlgorithm, MemoryError):
        sys.exit("djinn notes: cannot safely access local files or encryption provider")
