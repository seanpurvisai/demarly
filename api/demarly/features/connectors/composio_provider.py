"""Composio provider, on the installed `composio` SDK (0.35).

UNVERIFIED against the live service: no API key was available while this was built. The mapping
logic is covered by tests that stub the SDK client; the SDK calls follow the installed package
source (`composio/core/models/{connected_accounts,toolkits,tools,auth_configs}.py`).

* The Composio user id is the tenant id (one Composio user per workspace, as in Demarly v1).
* Connect: `auth_configs.list(toolkit_slug=...)` or create a Composio-managed auth config, then
  `connected_accounts.link(user_id, auth_config_id, callback_url=...)` (the hosted Connect Link;
  `initiate()` is being retired for managed OAuth).
* Confirm: `connected_accounts.get(id)`; the account's `user_id` must be this tenant.
* Tools: `tools.get_raw_composio_tools(toolkits=[...])` / `(search=..., toolkits=[...])`; risk from
  the MCP hint tags Composio puts on each tool, with "unknown means write".
* Execute: `tools.execute(slug, arguments, user_id=..., connected_account_id=...,
  dangerously_skip_version_check=True)` on a client with no retries, so one approval is one call.

The SDK is synchronous; every call runs in a worker thread. Nothing from Composio (URLs other than
the user-facing redirect, keys, headers, raw errors) is returned to agents.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

from .provider import (
    ConnectionCheck,
    ConnectorProvider,
    ConnectStart,
    ConnState,
    ExecutionResult,
    ProviderError,
    ToolInfo,
    ToolkitInfo,
    fallback_risk,
)

logger = logging.getLogger("demarly.connectors.composio")

EXECUTION_TIMEOUT_SECS = 30
CACHE_SECONDS = 600
TOOLKIT_PAGE_LIMIT = 500
TOOLS_PER_TOOLKIT_LIMIT = 1000

# Composio connected-account status -> provider-neutral state.
STATUS_MAP: dict[str, ConnState] = {
    "ACTIVE": "active",
    "INITIATED": "pending",
    "INITIALIZING": "pending",
    "EXPIRED": "expired",
    "INACTIVE": "expired",
    "REVOKED": "expired",
    "FAILED": "error",
}

# Hand-audited tools that run caller-supplied code or mutate behind a query-like name (from v1).
# Nothing overrides these.
ALWAYS_DESTRUCTIVE: frozenset[str] = frozenset(
    {
        "LINEAR_RUN_QUERY_OR_MUTATION",
        "SUPABASE_BETA_RUN_SQL_QUERY",
        "PRISMA_EXECUTE_SQL_QUERY",
        "GITHUB_REREQUEST_A_CHECK_RUN",
        "GOOGLE_SEARCH_CONSOLE_SUBMIT_SITEMAP",
    }
)
# Tools Composio tags read-only that can still write (v1: BigQuery's one endpoint runs INSERT too).
FORCE_WRITE: frozenset[str] = frozenset({"GOOGLEBIGQUERY_QUERY"})

HIDDEN = "hidden"
# Composio tag -> risk, in precedence order. mcpIgnore means "do not expose to a model".
TAG_RISKS: tuple[tuple[str, str], ...] = (
    ("mcpIgnore", HIDDEN),
    ("destructiveHint", "destructive"),
    ("writeOnlyHint", "write"),
    ("createHint", "write"),
    ("updateHint", "write"),
    ("readOnlyHint", "read"),
)

_OAUTH_SCHEMES = {"OAUTH2", "OAUTH1", "DCR_OAUTH", "CIMD_OAUTH", "S2S_OAUTH2"}


def classify_risk(slug: str, tags: list[str] | None) -> str:
    """`read`, `write`, `destructive`, or `hidden` (never served)."""
    upper = slug.strip().upper()
    if upper in ALWAYS_DESTRUCTIVE:
        return "destructive"
    present = set(tags or [])
    for tag, risk in TAG_RISKS:
        if tag in present:
            if risk == "read" and upper in FORCE_WRITE:
                return "write"
            return risk
    return fallback_risk(upper)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def map_toolkit(item: Any) -> ToolkitInfo:
    meta = _get(item, "meta") or {}
    categories = _get(meta, "categories") or []
    category = _get(categories[0], "name") if categories else None
    schemes = set(_get(item, "auth_schemes") or []) | set(_get(item, "composio_managed_auth_schemes") or [])
    if _get(item, "no_auth"):
        auth = "none"
    elif schemes & _OAUTH_SCHEMES or not schemes:
        auth = "oauth"
    else:
        auth = "api_key"
    slug = str(_get(item, "slug"))
    return ToolkitInfo(
        key=slug,
        name=str(_get(item, "name") or slug),
        description=str(_get(meta, "description") or ""),
        category=str(category or "other").lower(),
        logo_url=_get(meta, "logo") or None,
        auth=auth,  # type: ignore[arg-type]
    )


def map_tool(item: Any, toolkit_fallback: str | None = None) -> ToolInfo | None:
    """A Composio tool schema as a ToolInfo; None for tools hidden from models or deprecated."""
    slug = _get(item, "slug")
    if not isinstance(slug, str) or not slug:
        return None
    if _get(item, "is_deprecated"):
        return None
    risk = classify_risk(slug, _get(item, "tags"))
    if risk == HIDDEN:
        return None
    toolkit = _get(_get(item, "toolkit"), "slug") or toolkit_fallback or ""
    description = _get(item, "human_description") or _get(item, "description") or ""
    schema = _get(item, "input_parameters") or {}
    return ToolInfo(
        slug=slug.upper(),
        toolkit=str(toolkit).lower(),
        name=str(_get(item, "name") or slug),
        description=str(description),
        risk=risk,  # type: ignore[arg-type]
        input_schema=dict(schema) if isinstance(schema, dict) else {},
    )


def _is_not_found(exc: BaseException) -> bool:
    if getattr(exc, "status_code", None) == 404:
        return True
    if getattr(getattr(exc, "response", None), "status_code", None) == 404:
        return True
    return type(exc).__name__ in ("NotFoundError", "ToolNotFoundError")


def _safe_error(exc: BaseException) -> str:
    """Name the failure without echoing provider text (which may carry URLs or arguments)."""
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    return f"Composio call failed ({type(exc).__name__}{f', HTTP {status}' if status else ''})."


class ComposioProvider(ConnectorProvider):
    name = "composio"

    def __init__(
        self,
        *,
        api_key: str,
        client: Any = None,
        exec_client: Any = None,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._api_key = api_key
        self._client = client
        self._exec_client = exec_client if exec_client is not None else client
        self._factory = client_factory
        self._toolkits_cache: tuple[float, list[ToolkitInfo]] | None = None
        self._tools_cache: dict[str, tuple[float, list[ToolInfo]]] = {}
        self._auth_configs: dict[str, str] = {}

    @property
    def note(self) -> str | None:
        return "Connected to Composio. This integration has not been verified against the live service in this build."

    # --- clients ---------------------------------------------------------------------------

    def _make(self, **kwargs: Any) -> Any:
        if self._factory is not None:
            return self._factory(**kwargs)
        from composio import Composio

        return Composio(api_key=self._api_key, allow_tracking=False, **kwargs)

    def _control(self) -> Any:
        if self._client is None:
            self._client = self._make()
        return self._client

    def _executor(self) -> Any:
        # One physical attempt per execution: a retried write could run twice.
        if self._exec_client is None:
            self._exec_client = self._make(max_retries=0, timeout=EXECUTION_TIMEOUT_SECS)
        return self._exec_client

    async def _run(self, fn: Callable[[], Any]) -> Any:
        return await asyncio.to_thread(fn)

    # --- toolkits ----------------------------------------------------------------------------

    def _load_toolkits(self) -> list[ToolkitInfo]:
        items: list[ToolkitInfo] = []
        cursor = None
        seen: set[str] = set()
        while True:
            page = self._control().toolkits.list(limit=TOOLKIT_PAGE_LIMIT, sort_by="usage", cursor=cursor)
            items.extend(map_toolkit(item) for item in (_get(page, "items") or []))
            cursor = _get(page, "next_cursor")
            if not cursor or cursor in seen:
                return items
            seen.add(cursor)

    async def list_toolkits(self, query: str | None = None) -> list[ToolkitInfo]:
        now = time.monotonic()
        if self._toolkits_cache is None or now - self._toolkits_cache[0] > CACHE_SECONDS:
            try:
                items = await self._run(self._load_toolkits)
            except Exception as exc:
                raise ProviderError(_safe_error(exc)) from exc
            self._toolkits_cache = (now, items)
        items = self._toolkits_cache[1]
        if query and query.strip():
            q = query.strip().lower()
            items = [t for t in items if q in t.key.lower() or q in t.name.lower() or q in t.description.lower()]
        return list(items)

    # --- connections ---------------------------------------------------------------------------

    def _auth_config_id(self, toolkit: str) -> str:
        cached = self._auth_configs.get(toolkit)
        if cached:
            return cached
        client = self._control()
        configs = client.auth_configs.list(toolkit_slug=toolkit)
        items = list(_get(configs, "items") or [])
        enabled = [c for c in items if not _get(c, "is_disabled")]
        if enabled:
            config_id = _get(enabled[0], "id")
        else:
            created = client.auth_configs.create(toolkit, {"type": "use_composio_managed_auth"})
            config_id = _get(created, "id")
        if not config_id:
            raise ProviderError(f"Composio returned no auth config for {toolkit}.")
        self._auth_configs[toolkit] = str(config_id)
        return str(config_id)

    async def start_connection(self, tenant_id: UUID, toolkit: str, *, callback_url: str) -> ConnectStart:
        user_id = str(tenant_id)

        def call() -> ConnectStart:
            client = self._control()
            config_id = self._auth_config_id(toolkit)
            try:
                request = client.connected_accounts.link(user_id, config_id, callback_url=callback_url)
            except Exception as exc:
                if type(exc).__name__ != "ComposioMultipleConnectedAccountsError":
                    raise
                # Composio already holds an ACTIVE account for this tenant and toolkit (for example
                # after a local delete whose remote delete failed): adopt it.
                existing = client.connected_accounts.list(
                    user_ids=[user_id], auth_config_ids=[config_id], statuses=["ACTIVE"]
                )
                items = list(_get(existing, "items") or [])
                if not items:
                    raise
                return ConnectStart(
                    provider_connection_id=str(_get(items[0], "id")),
                    status="active",
                    account_label=_get(items[0], "alias") or None,
                )
            redirect = _get(request, "redirect_url")
            return ConnectStart(
                provider_connection_id=str(_get(request, "id")),
                status="pending" if redirect else STATUS_MAP.get(str(_get(request, "status") or ""), "pending"),
                redirect_url=redirect or None,
            )

        try:
            return await self._run(call)
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(_safe_error(exc)) from exc

    async def check_connection(self, tenant_id: UUID, provider_connection_id: str) -> ConnectionCheck:
        try:
            account = await self._run(lambda: self._control().connected_accounts.get(provider_connection_id))
        except Exception as exc:
            if _is_not_found(exc):
                return ConnectionCheck(status="expired", detail="The account no longer exists at Composio.")
            raise ProviderError(_safe_error(exc)) from exc
        owner = _get(account, "user_id")
        if owner is not None and str(owner) != str(tenant_id):
            # Never adopt another workspace's account.
            return ConnectionCheck(status="error", detail="The account belongs to another workspace.")
        if _get(account, "is_disabled"):
            return ConnectionCheck(status="expired", detail="The account is disabled.")
        status = STATUS_MAP.get(str(_get(account, "status") or ""), "error")
        return ConnectionCheck(status=status, account_label=_get(account, "alias") or None)

    async def delete_connection(self, tenant_id: UUID, provider_connection_id: str) -> None:
        try:
            await self._run(lambda: self._control().connected_accounts.delete(provider_connection_id))
        except Exception as exc:
            if _is_not_found(exc):
                return
            raise ProviderError(_safe_error(exc)) from exc

    # --- tools -----------------------------------------------------------------------------------

    async def list_tools(self, toolkit: str) -> list[ToolInfo]:
        now = time.monotonic()
        cached = self._tools_cache.get(toolkit)
        if cached and now - cached[0] <= CACHE_SECONDS:
            return list(cached[1])
        try:
            raw = await self._run(
                lambda: self._control().tools.get_raw_composio_tools(toolkits=[toolkit], limit=TOOLS_PER_TOOLKIT_LIMIT)
            )
        except Exception as exc:
            raise ProviderError(_safe_error(exc)) from exc
        tools = [t for item in raw or [] if (t := map_tool(item, toolkit)) is not None and t.toolkit == toolkit]
        tools.sort(key=lambda t: t.slug)
        self._tools_cache[toolkit] = (now, tools)
        return list(tools)

    async def search_tools(self, query: str, toolkits: list[str], *, limit: int = 10) -> list[ToolInfo]:
        if not toolkits:
            return []
        if not (query or "").strip():
            out: list[ToolInfo] = []
            for key in toolkits:
                out.extend(await self.list_tools(key))
            return out[:limit]
        try:
            raw = await self._run(
                lambda: self._control().tools.get_raw_composio_tools(
                    search=query, toolkits=list(toolkits), limit=max(limit * 3, 20)
                )
            )
        except Exception as exc:
            raise ProviderError(_safe_error(exc)) from exc
        wanted = set(toolkits)
        tools = [t for item in raw or [] if (t := map_tool(item)) is not None and t.toolkit in wanted]
        return tools[:limit]

    async def execute(
        self,
        tenant_id: UUID,
        tool: ToolInfo,
        arguments: dict[str, Any],
        *,
        provider_connection_id: str | None,
    ) -> ExecutionResult:
        def call() -> Any:
            kwargs: dict[str, Any] = {"user_id": str(tenant_id), "dangerously_skip_version_check": True}
            if provider_connection_id:
                kwargs["connected_account_id"] = provider_connection_id
            return self._executor().tools.execute(tool.slug, dict(arguments), **kwargs)

        try:
            response = await self._run(call)
        except Exception as exc:
            logger.warning("composio execute %s failed: %s", tool.slug, type(exc).__name__)
            return ExecutionResult(False, error=_safe_error(exc))
        if not _get(response, "successful", False):
            error = _get(response, "error")
            return ExecutionResult(False, data=_get(response, "data"), error=str(error or f"{tool.slug} failed.")[:500])
        return ExecutionResult(True, data=_get(response, "data"))
