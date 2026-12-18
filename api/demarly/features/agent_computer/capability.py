"""Sealed, short-lived screen capabilities (the path segment of a live-view URL).

A capability is a Fernet token (encrypted and authenticated with the workspace secrets key) over
the tenant, agent, policy, screen generation, control lease and an expiry. It names everything
the proxy needs, so the proxy never trusts a session, a query parameter or a provider URL from
the browser. The proxy still re-checks the database on every request: bumping the screen
generation or ending the control lease revokes a capability before it expires.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from uuid import UUID

from demarly.secrets import SecretsError, decrypt, encrypt

CAPABILITY_TTL_SECONDS = 600
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]+=*$")
MAX_TOKEN_LENGTH = 1024


@dataclass(frozen=True)
class ScreenCapability:
    tenant_id: UUID
    agent_id: UUID
    policy: str  # "view" | "control"
    generation: int
    lease_id: UUID | None
    expires_at: float


def seal(cap: ScreenCapability) -> str:
    body = {
        "v": 1,
        "t": str(cap.tenant_id),
        "a": str(cap.agent_id),
        "p": cap.policy,
        "g": cap.generation,
        "l": str(cap.lease_id) if cap.lease_id else None,
        "e": int(cap.expires_at),
    }
    return encrypt(json.dumps(body, separators=(",", ":")))


def issue(
    tenant_id: UUID, agent_id: UUID, policy: str, generation: int, lease_id: UUID | None, *, now: float | None = None
) -> ScreenCapability:
    if policy not in ("view", "control") or (policy == "control") != (lease_id is not None):
        raise ValueError("a control capability needs a lease; a view capability has none")
    now = time.time() if now is None else now
    return ScreenCapability(tenant_id, agent_id, policy, generation, lease_id, now + CAPABILITY_TTL_SECONDS)


def open_capability(token: str) -> ScreenCapability | None:
    """Decode a capability, or None for anything forged, malformed or from another key.
    Expiry is checked by the caller, because an open connection may outlive it."""
    if not isinstance(token, str) or len(token) > MAX_TOKEN_LENGTH or not _TOKEN_RE.fullmatch(token):
        return None
    try:
        body = json.loads(decrypt(token))
        if body.get("v") != 1 or body.get("p") not in ("view", "control"):
            return None
        lease = UUID(body["l"]) if body.get("l") else None
        if (body["p"] == "control") != (lease is not None):
            return None
        generation = body["g"]
        if not isinstance(generation, int) or isinstance(generation, bool):
            return None
        return ScreenCapability(UUID(body["t"]), UUID(body["a"]), body["p"], generation, lease, float(body["e"]))
    except (SecretsError, ValueError, KeyError, TypeError, UnicodeError):
        return None
