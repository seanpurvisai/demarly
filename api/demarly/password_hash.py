"""Scrypt password hashing shared by owner authentication and the offline CLI."""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from dataclasses import dataclass

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 1024
_PARAMETERS = "ln=15,r=8,p=3"
_FORMAT = re.compile(r"\$scrypt\$ln=15,r=8,p=3\$([A-Za-z0-9+/]{22})\$([A-Za-z0-9+/]{43})")


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8", errors="surrogatepass"), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2, dklen=32
    )


def _encode(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii").rstrip("=")


@dataclass(frozen=True, repr=False)
class PasswordHash:
    salt: bytes
    digest: bytes

    def verify(self, password: str) -> bool:
        return secrets.compare_digest(self.digest, _derive(password, self.salt))

    @classmethod
    def parse(cls, encoded: str) -> PasswordHash:
        match = _FORMAT.fullmatch(encoded)
        if match is None:
            raise ValueError("Invalid OWNER_PASSWORD_HASH. Use python -m demarly.scripts.hash_password to generate it.")
        return cls(base64.b64decode(match[1] + "=="), base64.b64decode(match[2] + "="))


def hash_password(password: str) -> str:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f"Password must contain {MIN_PASSWORD_LENGTH} to {MAX_PASSWORD_LENGTH} characters.")
    salt = secrets.token_bytes(16)
    return f"$scrypt${_PARAMETERS}${_encode(salt)}${_encode(_derive(password, salt))}"
