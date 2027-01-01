"""
The passwords of the agents' accounts. An agent needs the password itself to log in, so it cannot be a hash: it is
encrypted (AES-256-GCM), and the key lies in a file of the machine the store service runs on, neither in the database nor
in its dumps. Whoever loses the file loses the passwords: a copy of it belongs elsewhere.

The file has a line for each key, ``<version> <64 hex digits>``; the highest version encrypts, the older ones still read.
"""

from __future__ import annotations

import os
import re
import secrets
import stat
from pathlib import Path

from Crypto.Cipher import AES

KEY_FILE = Path.home() / ".config" / "aden-db" / "passwords.key"
NONCE, TAG = 12, 16
LINE = re.compile(r"(\d+) ([0-9a-f]{64})\Z")


class VaultError(RuntimeError):
    """The key file is missing or wrong, or the data are not what was encrypted. Never says a key or a password."""


class PasswordVault:
    """``keys``: version -> 32 bytes."""

    def __init__(self, keys: dict[int, bytes]):
        if not keys or any(len(k) != 32 for k in keys.values()):
            raise VaultError("no key, or one of the wrong length")
        self._keys = dict(keys)
        self.version = max(keys)

    def __repr__(self) -> str:
        return f"PasswordVault(version={self.version})"

    @classmethod
    def read(cls, path: Path = KEY_FILE) -> PasswordVault:
        try:
            with open(path, encoding="ascii") as f:
                if stat.S_IMODE(os.fstat(f.fileno()).st_mode) & 0o077:
                    raise VaultError(f"{path}: others may read it (chmod 600)")
                found = [LINE.match(line.strip()) for line in f if line.strip()]
        except (OSError, UnicodeDecodeError) as exc:
            raise VaultError(f"{path}: not readable ({type(exc).__name__})") from None
        if not all(found) or len({m[1] for m in found}) != len(found):
            raise VaultError(f"{path}: damaged")
        return cls({int(m[1]): bytes.fromhex(m[2]) for m in found})

    @classmethod
    def add_key(cls, path: Path = KEY_FILE) -> PasswordVault:
        """The first key, or a new one beside the old: what is encrypted from now on is with it."""
        version = cls.read(path).version + 1 if path.exists() else 1
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with open(fd, "w", encoding="ascii") as f:
            f.write(f"{version} {secrets.token_hex(32)}\n")
            f.flush()
            os.fsync(f.fileno())
        return cls.read(path)

    def encrypt(self, password: str, owner: str) -> tuple[bytes, int]:
        """
        The secret text and the version of the key. ``owner``: the account it belongs to; only with the same one it can
        be read, so nobody can put the password of one account into the row of another.
        """
        cipher = AES.new(self._keys[self.version], AES.MODE_GCM, nonce=secrets.token_bytes(NONCE), mac_len=TAG)
        cipher.update(owner.encode())
        text, tag = cipher.encrypt_and_digest(password.encode())
        return cipher.nonce + tag + text, self.version

    def decrypt(self, secret: bytes, version: int, owner: str) -> str:
        key = self._keys.get(version)
        if key is None:
            raise VaultError(f"{owner}: encrypted with key {version}, which is not in the file")
        try:
            cipher = AES.new(key, AES.MODE_GCM, nonce=secret[:NONCE], mac_len=TAG)
            cipher.update(owner.encode())
            return cipher.decrypt_and_verify(secret[NONCE + TAG:], secret[NONCE:NONCE + TAG]).decode()
        except ValueError:
            raise VaultError(f"{owner}: the password was changed from outside, or the key is another one") from None
