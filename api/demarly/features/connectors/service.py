"""Connections, tool modes, grants, tool resolution and execution.

`tenant_connections` (legacy-compatible) holds one row per (tenant, toolkit): `provider` is the
toolkit key, `composio_connection_id` the provider's connection id, `status` one of
`active | pending | expired | error`, and `metadata` carries `name`, `logo_url`, `account_label`,
`tool_mode`, `tools` and `last_used_at`.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

from demarly import db
from demarly.activity import log_activity
from demarly.core import links as links_core
from demarly.errors import ApiError, BadRequest, Conflict, NotFound
from demarly.events import TOPIC_TENANT, publish

from . import catalog, policy
from .provider import (
    ConnectionCheck,
    ConnectStart,
    ExecutionResult,
    ProviderError,
    ToolInfo,
    ToolkitInfo,
    get_provider,
    owner_toolkit,
)

logger = logging.getLogger("demarly.connectors")

API_STATUS = {"active": "connected", "pending": "pending", "expired": "needs_sign_in", "error": "error"}
KNOWLEDGE_KEY = "all"
MAX_RESULT_CHARS = 16_000
MAX_ARGUMENT_BYTES = 64_000
_CONN_COLUMNS = (
    "id, tenant_id, provider, composio_connection_id, status, connected_at, metadata, created_at, updated_at"
)


class ProviderFailed(ApiError):
    status_code = 502
    code = "provider_error"


# --------------------------------------------------------------------------------------------
# Shapes
# --------------------------------------------------------------------------------------------


def connection_out(row: dict[str, Any]) -> dict[str, Any]:
    meta = row.get("metadata") or {}
    mode = meta.get("tool_mode") if meta.get("tool_mode") in policy.TOOL_MODES else policy.DEFAULT_TOOL_MODE
    status = row["status"]
    return {
        "id": str(row["id"]),
        "toolkit": row["provider"],
        "name": meta.get("name") or row["provider"],
        "logo_url": meta.get("logo_url"),
        "status": API_STATUS.get(status, "error"),
        "account_label": meta.get("account_label"),
        "tool_mode": mode,
        "tools": list(meta.get("tools") or []) if mode == "custom" else None,
        "connected_at": row["connected_at"].isoformat() if row.get("connected_at") and status == "active" else None,
        "last_used_at": meta.get("last_used_at"),
        "created_at": row["created_at"].isoformat(),
    }


def tool_out(tool: ToolInfo, enabled: bool) -> dict[str, Any]:
    return {
        "slug": tool.slug,
        "name": tool.name,
        "description": tool.description,
        "risk": tool.risk,
        "enabled": enabled,
    }


def connection_caps(row: dict[str, Any]) -> tuple[str, list[str] | None]:
    meta = row.get("metadata") or {}
    mode = meta.get("tool_mode") if meta.get("tool_mode") in policy.TOOL_MODES else policy.DEFAULT_TOOL_MODE
    return mode, (list(meta.get("tools") or []) if mode == "custom" else None)


def with_query(url: str, **params: str) -> str:
    """`url` with query parameters added (replacing ones of the same name)."""
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in params]
    query.extend(params.items())
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def bound_result(data: Any, *, limit: int | None = None) -> dict[str, Any]:
    """Third-party output as data, capped in size. Over the cap it becomes truncated JSON text."""
    limit = MAX_RESULT_CHARS if limit is None else limit
    try:
        text = json.dumps(data, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(data)
    if len(text) <= limit:
        return {"data": data, "truncated": False}
    return {"data_text": text[:limit] + " …[truncated]", "truncated": True, "original_chars": len(text)}


async def _publish_connection(tenant_id: UUID, row: dict[str, Any], *, deleted: bool = False) -> None:
    payload: dict[str, Any] = {"connection": connection_out(row)}
    if deleted:
        payload["deleted"] = True
    await publish(tenant_id, TOPIC_TENANT, payload, event="connection")


# --------------------------------------------------------------------------------------------
# Connections
# --------------------------------------------------------------------------------------------


async def list_connection_rows(tenant_id: UUID) -> list[dict[str, Any]]:
    return await db.fetch(
        f"SELECT {_CONN_COLUMNS} FROM tenant_connections WHERE tenant_id = $1 ORDER BY created_at, id", tenant_id
    )


async def get_connection_row(tenant_id: UUID, connection_id: UUID) -> dict[str, Any] | None:
    return await db.fetchrow(
        f"SELECT {_CONN_COLUMNS} FROM tenant_connections WHERE tenant_id = $1 AND id = $2", tenant_id, connection_id
    )


async def get_connection_by_toolkit(tenant_id: UUID, toolkit: str) -> dict[str, Any] | None:
    return await db.fetchrow(
        f"SELECT {_CONN_COLUMNS} FROM tenant_connections WHERE tenant_id = $1 AND provider = $2", tenant_id, toolkit
    )


async def _require_connection(tenant_id: UUID, connection_id: UUID) -> dict[str, Any]:
    row = await get_connection_row(tenant_id, connection_id)
    if row is None:
        raise NotFound("Connection not found.")
    return row


async def list_connections(tenant_id: UUID) -> list[dict[str, Any]]:
    return [connection_out(r) for r in await list_connection_rows(tenant_id)]


async def list_toolkits(tenant_id: UUID, query: str | None) -> list[dict[str, Any]]:
    provider = get_provider()
    try:
        live = {t.key: t for t in await provider.list_toolkits()}
    except ProviderError as exc:
        raise ProviderFailed(str(exc)) from exc
    connected = {r["provider"]: str(r["id"]) for r in await list_connection_rows(tenant_id)}
    # Curated copy and categories are stable across providers. Keep provider auth
    # metadata and every additional toolkit the active provider supplies.
    directory = {t.key: replace(t, category=catalog.canonical_category(t.category)) for t in live.values()}
    directory.update(catalog.BY_KEY)
    ordered = (directory[key] for key in dict.fromkeys([*catalog.FEATURED, *directory]))
    needle = (query or "").strip().casefold()
    return [
        {
            "key": t.key,
            "name": t.name,
            "description": t.description,
            "category": t.category,
            "logo_url": t.logo_url or (catalog.logo_url(t.key) if provider.name == "composio" else None),
            "auth": live.get(t.key, t).auth,
            "connection_id": connected.get(t.key),
            "available": provider.name == "composio" or t.key in live,
            "featured": t.key in catalog.FEATURED,
        }
        for t in ordered
        if needle in " ".join((t.name, t.key, t.category, t.description)).casefold()
    ]


async def _save_connection(
    tenant_id: UUID,
    row: dict[str, Any],
    result: ConnectStart | ConnectionCheck,
    *,
    user_id: UUID | None,
    info: ToolkitInfo | None = None,
) -> dict[str, Any]:
    """Apply the provider response and complete setup cards in one transaction, after remote I/O."""
    from . import approvals  # approvals imports this module

    starting = isinstance(result, ConnectStart)
    remote_id = row["composio_connection_id"]
    metadata = {}
    if starting:
        assert info is not None
        remote_id = result.provider_connection_id
        metadata = {"name": info.name, "logo_url": info.logo_url, "account_label": result.account_label}
    elif result.account_label is not None:
        metadata["account_label"] = result.account_label

    async with db.transaction():
        await approvals.lock_requests(tenant_id)
        # The local id is reused on OAuth restart. Ignore a poll for a replaced account or
        # a state that changed while the provider was answering.
        updated = await db.fetchrow(
            f"""
            UPDATE tenant_connections SET
                composio_connection_id = $3, status = $4, metadata = metadata || $5::jsonb,
                connected_at = CASE WHEN $4 <> 'active' THEN NULL
                                    WHEN status = 'active' THEN coalesce(connected_at, statement_timestamp())
                                    ELSE statement_timestamp() END,
                updated_at = statement_timestamp()
            WHERE tenant_id = $1 AND id = $2
              AND composio_connection_id IS NOT DISTINCT FROM $6 AND status = $7
            RETURNING {_CONN_COLUMNS}
            """,
            tenant_id,
            row["id"],
            remote_id,
            result.status,
            metadata,
            row["composio_connection_id"],
            row["status"],
        )
        if updated is None:
            current = await _require_connection(tenant_id, row["id"])
            if starting:
                raise Conflict("The connection changed during setup. Refresh and try again.")
            return current

        if starting or updated["status"] != row["status"]:
            await _publish_connection(tenant_id, updated)
            if starting or updated["status"] == "active":
                await log_activity(
                    tenant_id,
                    actor_type="user",
                    actor_id=user_id,
                    action="connector.connected" if updated["status"] == "active" else "connector.connect_started",
                    entity_type="connection",
                    entity_id=row["id"],
                    details={"toolkit": row["provider"]},
                )
        if updated["status"] == "active":
            await approvals.resolve_connected_requests(tenant_id, row["provider"], decided_by=user_id)
    return updated


async def start_connection(
    tenant_id: UUID, toolkit: str, return_url: str, *, user_id: UUID | None = None
) -> tuple[dict[str, Any], str | None]:
    """Create (or restart) the tenant's connection to `toolkit`. Returns (Connection, redirect_url)."""
    provider = get_provider()
    toolkit = toolkit.strip().lower()
    toolkit = catalog.ALIASES.get(toolkit, toolkit)
    try:
        info = await provider.get_toolkit(toolkit)
    except ProviderError as exc:
        raise ProviderFailed(str(exc)) from exc
    if info is None:
        if toolkit in catalog.BY_KEY and provider.name == "composio":
            info = catalog.BY_KEY[toolkit]
        elif toolkit in catalog.BY_KEY:
            raise BadRequest(
                "Set COMPOSIO_API_KEY in .env (see .env.example) and restart the API to connect this app.",
                code="composio_key_required",
            )
    if info is None:
        raise NotFound(f"Unknown app: {toolkit}.", code="unknown_toolkit")
    parts = urlsplit(return_url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise BadRequest("return_url must be an absolute http(s) URL.")

    row = await get_connection_by_toolkit(tenant_id, toolkit)
    if row is None:
        row = await db.fetchrow(
            f"""
            INSERT INTO tenant_connections (tenant_id, provider, status, connected_at, metadata)
            VALUES ($1, $2, 'pending', NULL, $3)
            ON CONFLICT (tenant_id, provider) DO UPDATE SET status = tenant_connections.status
            RETURNING {_CONN_COLUMNS}
            """,
            tenant_id,
            toolkit,
            {"name": info.name, "logo_url": info.logo_url, "tool_mode": policy.DEFAULT_TOOL_MODE, "tools": None},
        )
    assert row is not None
    if row["status"] == "active":
        raise Conflict(
            f"{info.name} is already connected.",
            code="already_connected",
            details={"connection_id": str(row["id"])},
        )

    callback = with_query(return_url, connection=str(row["id"]))
    try:
        started = await provider.start_connection(tenant_id, toolkit, callback_url=callback)
    except ProviderError as exc:
        await db.execute(
            """
            UPDATE tenant_connections SET status = 'error', connected_at = NULL, updated_at = now()
            WHERE tenant_id = $1 AND id = $2 AND composio_connection_id IS NOT DISTINCT FROM $3 AND status = $4
            """,
            tenant_id,
            row["id"],
            row["composio_connection_id"],
            row["status"],
        )
        raise ProviderFailed(str(exc)) from exc

    row = await _save_connection(tenant_id, row, started, user_id=user_id, info=info)
    return connection_out(row), started.redirect_url


async def confirm_connection(tenant_id: UUID, connection_id: UUID, *, user_id: UUID | None = None) -> dict[str, Any]:
    row = await _require_connection(tenant_id, connection_id)
    if not row["composio_connection_id"]:
        return connection_out(row)
    try:
        check = await get_provider().check_connection(tenant_id, row["composio_connection_id"])
    except ProviderError as exc:
        raise ProviderFailed(str(exc)) from exc
    updated = await _save_connection(tenant_id, row, check, user_id=user_id)
    return connection_out(updated)


async def delete_connection(tenant_id: UUID, connection_id: UUID, *, user_id: UUID | None = None) -> None:
    from . import approvals

    row = await _require_connection(tenant_id, connection_id)
    if row["composio_connection_id"]:
        try:
            await get_provider().delete_connection(tenant_id, row["composio_connection_id"])
        except ProviderError as exc:
            # The local row goes anyway; a stale remote account is adopted on the next connect.
            logger.warning("remote delete of connection %s failed: %s", connection_id, exc)

    async with db.transaction():
        await approvals.lock_requests(tenant_id)
        deleted = await db.execute_count(
            """
            DELETE FROM tenant_connections
            WHERE tenant_id = $1 AND id = $2 AND composio_connection_id IS NOT DISTINCT FROM $3
            """,
            tenant_id,
            connection_id,
            row["composio_connection_id"],
        )
        if not deleted:
            await _require_connection(tenant_id, connection_id)
            raise Conflict("The connection changed during disconnect. Refresh and try again.")
        await db.execute(
            "DELETE FROM link_grants WHERE tenant_id = $1 AND resource_type = 'connector' AND resource_key = $2",
            tenant_id,
            row["provider"],
        )
        await _publish_connection(tenant_id, row, deleted=True)
        await log_activity(
            tenant_id,
            actor_type="user",
            actor_id=user_id,
            action="connector.disconnected",
            entity_type="connection",
            entity_id=connection_id,
            details={"toolkit": row["provider"]},
        )


async def _provider_tools(toolkit: str) -> list[ToolInfo]:
    try:
        return await get_provider().list_tools(toolkit)
    except ProviderError as exc:
        raise ProviderFailed(str(exc)) from exc


async def list_connection_tools(tenant_id: UUID, connection_id: UUID) -> list[dict[str, Any]]:
    row = await _require_connection(tenant_id, connection_id)
    mode, tools = connection_caps(row)
    order = {"read": 0, "write": 1, "destructive": 2}
    items = sorted(await _provider_tools(row["provider"]), key=lambda t: (order.get(t.risk, 9), t.slug))
    return [tool_out(t, policy.mode_covers(mode, tools, t.slug, t.risk)) for t in items]


async def set_tool_mode(
    tenant_id: UUID, connection_id: UUID, mode: str, tools: list[str] | None, *, user_id: UUID | None = None
) -> dict[str, Any]:
    row = await _require_connection(tenant_id, connection_id)
    if mode not in policy.TOOL_MODES:
        raise BadRequest(f"Unknown tool mode: {mode}.", details={"allowed": list(policy.TOOL_MODES)})
    stored: list[str] | None = None
    if mode == "custom":
        stored = await _validate_tools(row["provider"], tools)
    updated = await db.fetchrow(
        f"""
        UPDATE tenant_connections
        SET metadata = metadata || jsonb_build_object('tool_mode', $3::text, 'tools', $4::jsonb), updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        RETURNING {_CONN_COLUMNS}
        """,
        tenant_id,
        connection_id,
        mode,
        stored,
    )
    assert updated is not None
    await _publish_connection(tenant_id, updated)
    await log_activity(
        tenant_id,
        actor_type="user",
        actor_id=user_id,
        action="connector.tools_changed",
        entity_type="connection",
        entity_id=connection_id,
        details={"toolkit": row["provider"], "mode": mode, "tool_count": len(stored or [])},
    )
    return connection_out(updated)


async def _validate_tools(toolkit: str, tools: list[str] | None) -> list[str]:
    if tools is None:
        raise BadRequest("A custom selection needs a list of tools.")
    known = {t.slug for t in await _provider_tools(toolkit)}
    cleaned = list(dict.fromkeys(t.strip().upper() for t in tools if t and t.strip()))
    unknown = [t for t in cleaned if t not in known]
    if unknown:
        raise BadRequest(
            f"Unknown tool for {toolkit}: {', '.join(unknown)}.", code="unknown_tool", details={"unknown": unknown}
        )
    return cleaned


# --------------------------------------------------------------------------------------------
# Grants
# --------------------------------------------------------------------------------------------


def grant_out(link_id: UUID, resource_type: str, key: str, mode: str, tools: list[str] | None, explicit: bool) -> dict:
    return {
        "link_id": str(link_id),
        "resource_type": resource_type,
        "resource_key": key,
        "mode": mode,
        "tools": list(tools or []) if mode == "custom" else None,
        "explicit": explicit,
    }


async def _grant_rows(tenant_id: UUID, link_id: UUID | None = None) -> dict[tuple[UUID, str, str], dict]:
    rows = await db.fetch(
        """
        SELECT link_id, resource_type, resource_key, mode, tools FROM link_grants
        WHERE tenant_id = $1 AND ($2::uuid IS NULL OR link_id = $2)
        """,
        tenant_id,
        link_id,
    )
    return {(r["link_id"], r["resource_type"], r["resource_key"]): r for r in rows}


async def list_grants(tenant_id: UUID) -> list[dict[str, Any]]:
    """The filled-in matrix: every (link, connection) plus one knowledge entry per link."""
    links = await links_core.list_links(tenant_id)
    connections = await list_connection_rows(tenant_id)
    explicit = await _grant_rows(tenant_id)
    out: list[dict[str, Any]] = []
    for link in links:
        for conn in connections:
            row = explicit.get((link["id"], "connector", conn["provider"]))
            if row is not None:
                out.append(grant_out(link["id"], "connector", conn["provider"], row["mode"], row["tools"], True))
            else:
                out.append(
                    grant_out(link["id"], "connector", conn["provider"], policy.DEFAULT_CONNECTOR_GRANT, None, False)
                )
        row = explicit.get((link["id"], "knowledge", KNOWLEDGE_KEY))
        mode = policy.effective_knowledge_mode(link["scopes"], row["mode"] if row else None)
        out.append(grant_out(link["id"], "knowledge", KNOWLEDGE_KEY, mode, None, row is not None))
    return out


async def put_grant(
    tenant_id: UUID,
    *,
    link_id: UUID,
    resource_type: str,
    resource_key: str,
    mode: str,
    tools: list[str] | None,
    user_id: UUID | None = None,
) -> dict[str, Any]:
    link = await links_core.get_link(tenant_id, link_id)
    if link is None or link["status"] == "revoked":
        raise NotFound("Link not found.")
    stored_tools: list[str] = []
    if resource_type == "connector":
        if mode not in policy.CONNECTOR_MODES:
            raise BadRequest(
                f"Unknown connector grant mode: {mode}.", details={"allowed": list(policy.CONNECTOR_MODES)}
            )
        conn = await get_connection_by_toolkit(tenant_id, resource_key)
        if conn is None:
            raise NotFound(f"No connection for {resource_key}.")
        if mode == "custom":
            stored_tools = await _validate_tools(resource_key, tools)
    elif resource_type == "knowledge":
        if mode not in policy.KNOWLEDGE_MODES:
            raise BadRequest(
                f"Unknown knowledge grant mode: {mode}.", details={"allowed": list(policy.KNOWLEDGE_MODES)}
            )
        resource_key = KNOWLEDGE_KEY
    else:
        raise BadRequest("resource_type must be connector or knowledge.")
    row = await db.fetchrow(
        """
        INSERT INTO link_grants (tenant_id, link_id, resource_type, resource_key, mode, tools)
        VALUES ($1, $2, $3, $4, $5, $6)
        ON CONFLICT (tenant_id, link_id, resource_type, resource_key)
        DO UPDATE SET mode = EXCLUDED.mode, tools = EXCLUDED.tools, updated_at = now()
        RETURNING link_id, resource_type, resource_key, mode, tools
        """,
        tenant_id,
        link_id,
        resource_type,
        resource_key,
        mode,
        stored_tools,
    )
    assert row is not None
    await log_activity(
        tenant_id,
        actor_type="user",
        actor_id=user_id,
        action="grant.changed",
        entity_type="link",
        entity_id=link_id,
        details={"resource_type": resource_type, "resource_key": resource_key, "mode": mode},
    )
    if resource_type == "knowledge":
        effective = policy.effective_knowledge_mode(link["scopes"], row["mode"])
        return grant_out(link_id, "knowledge", KNOWLEDGE_KEY, effective, None, True)
    return grant_out(link_id, resource_type, resource_key, row["mode"], row["tools"], True)


async def connector_grant(tenant_id: UUID, link_id: UUID, toolkit: str) -> tuple[str, list[str] | None]:
    row = await db.fetchrow(
        """
        SELECT mode, tools FROM link_grants
        WHERE tenant_id = $1 AND link_id = $2 AND resource_type = 'connector' AND resource_key = $3
        """,
        tenant_id,
        link_id,
        toolkit,
    )
    if row is None:
        return policy.DEFAULT_CONNECTOR_GRANT, None
    return row["mode"], list(row["tools"] or [])


async def knowledge_access(tenant_id: UUID, link_id: UUID, scopes: frozenset[str] | list[str]) -> str:
    """`none | read | propose` for a link (for the knowledge package and the MCP tools)."""
    mode = await db.fetchval(
        """
        SELECT mode FROM link_grants
        WHERE tenant_id = $1 AND link_id = $2 AND resource_type = 'knowledge' AND resource_key = $3
        """,
        tenant_id,
        link_id,
        KNOWLEDGE_KEY,
    )
    return policy.effective_knowledge_mode(scopes, mode)


# --------------------------------------------------------------------------------------------
# Tool resolution, access and execution (used by the MCP tools and by approvals)
# --------------------------------------------------------------------------------------------


def write_policy_of(link: dict[str, Any] | None) -> str:
    value = ((link or {}).get("config") or {}).get("write_policy")
    return value if value in policy.WRITE_POLICIES else policy.DEFAULT_WRITE_POLICY


async def resolve_tool(tenant_id: UUID, slug: str) -> tuple[ToolInfo | None, dict[str, Any] | None, str | None]:
    """(tool, connection row, toolkit) for a slug. The toolkit is resolved against every toolkit the
    provider knows (longest prefix), so a nested toolkit's tool never lands on its parent."""
    slug = slug.strip().upper()
    rows = await list_connection_rows(tenant_id)
    connected = {r["provider"]: r for r in rows}
    try:
        known = {t.key for t in await get_provider().list_toolkits(None)}
    except ProviderError as exc:
        raise ProviderFailed(str(exc)) from exc
    toolkit = owner_toolkit(slug, known | set(connected))
    if toolkit is None:
        return None, None, None
    conn = connected.get(toolkit)
    if conn is None:
        return None, None, toolkit
    tool = next((t for t in await _provider_tools(toolkit) if t.slug == slug), None)
    return tool, conn, toolkit


async def tool_access(
    tenant_id: UUID,
    *,
    link_id: UUID,
    scopes: frozenset[str],
    write_policy: str,
    tool: ToolInfo,
    connection: dict[str, Any] | None,
) -> policy.ToolAccess:
    tool_mode, tenant_tools = connection_caps(connection) if connection else (policy.DEFAULT_TOOL_MODE, None)
    grant_mode, grant_tools = await connector_grant(tenant_id, link_id, tool.toolkit)
    return policy.decide_tool_access(
        scopes=scopes,
        connection_status=connection["status"] if connection else None,
        tool_mode=tool_mode,
        tenant_tools=tenant_tools,
        grant_mode=grant_mode,
        grant_tools=grant_tools,
        slug=tool.slug,
        risk=tool.risk,
        write_policy=write_policy,
    )


async def execute_tool(
    tenant_id: UUID,
    tool: ToolInfo,
    connection: dict[str, Any],
    arguments: dict[str, Any],
    *,
    actor_type: str,
    actor_id: UUID | None,
    via: str,
) -> ExecutionResult:
    """Run a tool through the provider, record last use and audit (slug and outcome only)."""
    result = await get_provider().execute(
        tenant_id, tool, arguments, provider_connection_id=connection.get("composio_connection_id")
    )
    await db.execute(
        """
        UPDATE tenant_connections
        SET metadata = metadata || jsonb_build_object('last_used_at', to_jsonb(now())), updated_at = now()
        WHERE tenant_id = $1 AND id = $2
        """,
        tenant_id,
        connection["id"],
    )
    await log_activity(
        tenant_id,
        actor_type=actor_type,
        actor_id=actor_id,
        action="connector.execute",
        entity_type="connector_tool",
        entity_id=tool.slug,
        details={
            "tool": tool.slug,
            "toolkit": tool.toolkit,
            "outcome": "ok" if result.successful else "failed",
            "via": via,
        },
    )
    return result
