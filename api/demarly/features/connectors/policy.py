"""Who may call which connector tool, and how. Pure functions, no I/O; the decision table is in
docs/build/CONNECTORS.md and tested in tests/connectors/test_policy.py.

Four layers, each can only narrow:

1. Link scope: `connectors:read` for any tool, plus `connectors:write` for write/destructive tools.
2. Connection: the tenant has connected the toolkit and it is active.
3. Tenant-level cap on the connection (`tool_mode`): `read` = read tools; `read_write` = read and
   write tools; `custom` = exactly the listed tools (the only way to enable a destructive tool).
4. Link grant: `none`; `read` (the default) = read tools; `read_write` = read and write tools;
   `custom` = exactly the listed tools (the only way to grant a destructive tool).

An allowed write then runs at once only when the link's `write_policy` is `allow` and the tool is
not destructive; otherwise it becomes an approval. Destructive tools always need approval.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

CONNECTOR_MODES: tuple[str, ...] = ("none", "read", "read_write", "custom")
TOOL_MODES: tuple[str, ...] = ("read", "read_write", "custom")
KNOWLEDGE_MODES: tuple[str, ...] = ("none", "read", "propose")
WRITE_POLICIES: tuple[str, ...] = ("require_approval", "allow")

DEFAULT_CONNECTOR_GRANT = "read"
DEFAULT_TOOL_MODE = "read_write"
DEFAULT_WRITE_POLICY = "require_approval"

Execution = Literal["now", "approval"]


@dataclass(frozen=True)
class ToolAccess:
    allowed: bool
    reason: str  # "ok" or a stable refusal code
    execution: Execution | None = None  # set when allowed
    message: str = ""

    @property
    def needs_approval(self) -> bool:
        return self.execution == "approval"


def _deny(reason: str, message: str) -> ToolAccess:
    return ToolAccess(False, reason, None, message)


def mode_covers(mode: str, tools: Iterable[str] | None, slug: str, risk: str) -> bool:
    """Whether a tool mode (tenant cap or link grant) switches this tool on."""
    if mode == "read":
        return risk == "read"
    if mode == "read_write":
        return risk in ("read", "write")
    if mode == "custom":
        return slug.upper() in {t.upper() for t in (tools or ())}
    return False


def decide_tool_access(
    *,
    scopes: Iterable[str],
    connection_status: str | None,
    tool_mode: str,
    tenant_tools: Iterable[str] | None,
    grant_mode: str,
    grant_tools: Iterable[str] | None,
    slug: str,
    risk: str,
    write_policy: str = DEFAULT_WRITE_POLICY,
) -> ToolAccess:
    """The single decision for "may this link call this tool, and does it need approval?".

    `connection_status` is the stored status (`active` means usable; None means not connected).
    `grant_mode` is the effective grant (pass `DEFAULT_CONNECTOR_GRANT` when no row exists).
    Unknown risks are treated as `write`.
    """
    held = frozenset(scopes)
    if risk not in ("read", "write", "destructive"):
        risk = "write"
    if "connectors:read" not in held:
        return _deny("missing_scope", "This link does not hold the connectors:read scope.")
    if connection_status is None:
        return _deny("not_connected", "This app is not connected in this workspace.")
    if connection_status != "active":
        return _deny("connection_inactive", "This app's connection needs attention in Connectors.")
    if not mode_covers(tool_mode, tenant_tools, slug, risk):
        return _deny("disabled_by_workspace", f"{slug} is switched off for this workspace.")
    if grant_mode == "none":
        return _deny("not_granted", "This link has no access to this app.")
    if not mode_covers(grant_mode, grant_tools, slug, risk):
        if risk == "read":
            return _deny("not_granted", f"This link is not granted {slug}.")
        return _deny("write_not_granted", f"This link may not use {slug}; it needs a read-write or custom grant.")
    if risk == "read":
        return ToolAccess(True, "ok", "now")
    if "connectors:write" not in held:
        return _deny("missing_scope", "This link does not hold the connectors:write scope.")
    if risk == "write" and write_policy == "allow":
        return ToolAccess(True, "ok", "now")
    return ToolAccess(True, "ok", "approval")


def default_knowledge_mode(scopes: Iterable[str]) -> str:
    held = frozenset(scopes)
    if "kb:write" in held:
        return "propose"
    if "kb:read" in held:
        return "read"
    return "none"


def effective_knowledge_mode(scopes: Iterable[str], grant_mode: str | None) -> str:
    """Knowledge access for a link: the explicit grant, never beyond what its scopes allow."""
    held = frozenset(scopes)
    mode = grant_mode if grant_mode in KNOWLEDGE_MODES else default_knowledge_mode(held)
    if mode == "propose" and "kb:write" not in held:
        mode = "read"
    if mode == "read" and "kb:read" not in held and "kb:write" not in held:
        mode = "none"
    return mode
