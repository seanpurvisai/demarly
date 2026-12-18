"""Identifiers: prefixed public ids, bearer tokens, per-tenant counters."""

from __future__ import annotations

import secrets as _stdlib_secrets
from uuid import UUID

from demarly import db

# Lowercase letters and digits without the look-alikes (0/o, 1/l/i).
_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"

TOKEN_PREFIX = "dml_"


def new_public_id(prefix: str, length: int = 12) -> str:
    """`new_public_id("lnk")` -> `lnk_7k2m9x4qpb3d`. About 59 bits of randomness at the default length."""
    prefix = prefix.rstrip("_")
    if not prefix.isalnum():
        raise ValueError(f"public id prefix must be alphanumeric: {prefix!r}")
    body = "".join(_stdlib_secrets.choice(_ALPHABET) for _ in range(length))
    return f"{prefix}_{body}"


def new_token() -> str:
    """A bearer token: recognisable prefix plus 256 random bits. Embeds nothing else."""
    return TOKEN_PREFIX + _stdlib_secrets.token_urlsafe(32)


def new_request_id() -> str:
    return "req_" + _stdlib_secrets.token_hex(8)


async def next_number(tenant_id: UUID, counter: str) -> int:
    """Next value of a per-tenant counter, starting at 1 (for display ids such as HO-0042).

    Runs inside the caller's transaction when there is one, so a rolled-back insert does not
    burn a number.
    """
    return await db.fetchval(
        """
        INSERT INTO tenant_counters (tenant_id, name, value) VALUES ($1, $2, 1)
        ON CONFLICT (tenant_id, name) DO UPDATE SET value = tenant_counters.value + 1
        RETURNING value
        """,
        tenant_id,
        counter,
    )
