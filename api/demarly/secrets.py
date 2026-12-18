"""Encrypted secrets (Fernet), stored in the `secrets` table.

    await put_secret(tenant_id, "agent/<agent id>/api_key", value)
    value = await get_secret(tenant_id, "agent/<agent id>/api_key")     # str | None
    values = await get_secrets(tenant_id, "agent/<agent id>/")          # {"api_key": "..."}

Key: `SECRETS_KEY` (a Fernet key; several comma-separated keys rotate, first one encrypts).
When it is unset the local build generates `DATA_DIR/secrets.key` once and reuses it. Losing the
key makes stored secrets unreadable, by design.

Note: this module is `demarly.secrets`. `import secrets` elsewhere still means the standard
library as long as code is not run with `api/demarly` as the working directory.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from demarly import db
from demarly.config import Settings, get_settings


class SecretsError(RuntimeError):
    pass


def _load_or_create_dev_key(data_dir: Path) -> str:
    path = data_dir / "secrets.key"
    try:
        return path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        pass
    data_dir.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    try:
        # "x": fail if another process created the file first, then read theirs.
        with open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as handle:
            handle.write(key)
        return key.decode("ascii")
    except FileExistsError:
        return path.read_text(encoding="ascii").strip()


@lru_cache(maxsize=4)
def _fernet(configured_key: str | None, data_dir: str) -> MultiFernet:
    raw = configured_key or _load_or_create_dev_key(Path(data_dir))
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    try:
        return MultiFernet([Fernet(k.encode("ascii")) for k in keys])
    except (ValueError, TypeError) as exc:
        raise SecretsError(
            "SECRETS_KEY is not a valid Fernet key. Generate one with: "
            'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'
        ) from exc


def configured_cipher(settings: Settings) -> MultiFernet:
    if settings.auth_mode != "local" and not settings.secrets_key:
        raise SecretsError("SECRETS_KEY must be configured outside AUTH_MODE=local. Supply a persistent Fernet key.")
    return _fernet(settings.secrets_key, str(settings.data_dir))


def encrypt(plaintext: str) -> str:
    return configured_cipher(get_settings()).encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(ciphertext: str) -> str:
    try:
        return configured_cipher(get_settings()).decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise SecretsError("Stored secret could not be decrypted (wrong or rotated SECRETS_KEY).") from exc


def hint(plaintext: str) -> str:
    """Last four characters for display, or nothing for short values."""
    return plaintext[-4:] if len(plaintext) >= 12 else ""


async def put_secret(tenant_id: UUID, name: str, value: str) -> UUID:
    """Create or replace a secret. Returns its id."""
    return await db.fetchval(
        """
        INSERT INTO secrets (tenant_id, name, ciphertext, hint) VALUES ($1, $2, $3, $4)
        ON CONFLICT (tenant_id, name) DO UPDATE SET ciphertext = EXCLUDED.ciphertext, hint = EXCLUDED.hint
        RETURNING id
        """,
        tenant_id,
        name,
        encrypt(value),
        hint(value),
    )


async def get_secret(tenant_id: UUID, name: str) -> str | None:
    ciphertext = await db.fetchval("SELECT ciphertext FROM secrets WHERE tenant_id = $1 AND name = $2", tenant_id, name)
    return decrypt(ciphertext) if ciphertext is not None else None


async def get_secrets(tenant_id: UUID, prefix: str) -> dict[str, str]:
    """Decrypt every secret whose name starts with `prefix`; keys are the names minus the prefix."""
    rows = await db.fetch(
        "SELECT name, ciphertext FROM secrets WHERE tenant_id = $1 AND starts_with(name, $2) ORDER BY name",
        tenant_id,
        prefix,
    )
    return {row["name"][len(prefix) :]: decrypt(row["ciphertext"]) for row in rows}


async def list_secrets(tenant_id: UUID, prefix: str = "") -> list[dict]:
    """Names and hints only. Never returns values."""
    return await db.fetch(
        """
        SELECT id, name, hint, created_at, updated_at FROM secrets
        WHERE tenant_id = $1 AND starts_with(name, $2) ORDER BY name
        """,
        tenant_id,
        prefix,
    )


async def delete_secret(tenant_id: UUID, name: str) -> bool:
    return await db.execute_count("DELETE FROM secrets WHERE tenant_id = $1 AND name = $2", tenant_id, name) > 0


async def delete_secrets(tenant_id: UUID, prefix: str) -> int:
    if not prefix:
        raise ValueError("refusing to delete every secret: prefix is empty")
    return await db.execute_count(
        "DELETE FROM secrets WHERE tenant_id = $1 AND starts_with(name, $2)", tenant_id, prefix
    )
