"""The connector provider interface.

One provider per process, chosen from settings: `ComposioProvider` when `COMPOSIO_API_KEY` is set,
otherwise `FakeProvider` (demo apps with state in Postgres, so the product works offline). With
`CONNECTORS_DEMO=1` and no key, `DemoProvider` shows the real app directory with canned results.

Everything Demarly knows about third-party apps goes through this interface. Provider URLs, keys
and headers never leave it: agents see tool slugs, descriptions, argument schemas and results.

    provider = get_provider()
    tools = await provider.list_tools("mail")
"""

from __future__ import annotations

import abc
import os
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from demarly.config import get_settings

Risk = Literal["read", "write", "destructive"]
RISKS: tuple[str, ...] = ("read", "write", "destructive")
# Provider-side connection state, before mapping to the API vocabulary.
ConnState = Literal["active", "pending", "expired", "error"]

_DELETE_MARKERS = frozenset({"DELETE", "REMOVE", "TRASH", "DESTROY", "PURGE", "ERASE", "WIPE"})


@dataclass(frozen=True)
class ToolkitInfo:
    key: str
    name: str
    description: str = ""
    category: str = "other"
    logo_url: str | None = None
    auth: Literal["oauth", "api_key", "none"] = "oauth"


@dataclass(frozen=True)
class ToolInfo:
    slug: str
    toolkit: str
    name: str
    description: str
    risk: Risk
    input_schema: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ConnectStart:
    """Result of starting a connection. `redirect_url` is None when it connected at once."""

    provider_connection_id: str
    status: ConnState
    redirect_url: str | None = None
    account_label: str | None = None


@dataclass(frozen=True)
class ConnectionCheck:
    status: ConnState
    account_label: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class ExecutionResult:
    successful: bool
    data: Any = None
    error: str | None = None


class ProviderError(Exception):
    """A provider call failed. The message is safe to show (no URLs, keys or arguments)."""


class ConnectorProvider(abc.ABC):
    """What Demarly needs from a connector platform. All methods are async; tenant-scoped calls
    take the tenant id, which is the provider's user id."""

    name: str = "abstract"

    @property
    def configured(self) -> bool:
        return True

    @property
    def note(self) -> str | None:
        return None

    @abc.abstractmethod
    async def list_toolkits(self, query: str | None = None) -> list[ToolkitInfo]:
        """Apps a tenant can connect, filtered by a free-text query."""

    async def get_toolkit(self, key: str) -> ToolkitInfo | None:
        for toolkit in await self.list_toolkits(None):
            if toolkit.key == key:
                return toolkit
        return None

    @abc.abstractmethod
    async def start_connection(self, tenant_id: UUID, toolkit: str, *, callback_url: str) -> ConnectStart:
        """Begin connecting an app. Returns a redirect URL for OAuth, or a connection that is
        already active."""

    @abc.abstractmethod
    async def check_connection(self, tenant_id: UUID, provider_connection_id: str) -> ConnectionCheck:
        """Poll a connection (after the OAuth return, or to reconcile)."""

    @abc.abstractmethod
    async def delete_connection(self, tenant_id: UUID, provider_connection_id: str) -> None:
        """Remove the connection at the provider. Already gone counts as success."""

    @abc.abstractmethod
    async def list_tools(self, toolkit: str) -> list[ToolInfo]:
        """Every tool of a toolkit with its risk. Tools a provider hides from models are left out."""

    @abc.abstractmethod
    async def search_tools(self, query: str, toolkits: list[str], *, limit: int = 10) -> list[ToolInfo]:
        """Tools across `toolkits` that match an intent, best first."""

    @abc.abstractmethod
    async def execute(
        self,
        tenant_id: UUID,
        tool: ToolInfo,
        arguments: dict[str, Any],
        *,
        provider_connection_id: str | None,
    ) -> ExecutionResult:
        """Run one tool for a tenant. Never raises for a tool-level failure; returns
        `ExecutionResult(successful=False, error=...)`."""


def fallback_risk(slug: str) -> Risk:
    """Risk of a tool the provider has not annotated: unknown means write; a slug that names a
    deletion is destructive."""
    tokens = set(slug.strip().upper().split("_"))
    return "destructive" if tokens & _DELETE_MARKERS else "write"


def owner_toolkit(slug: str, toolkits: set[str]) -> str | None:
    """The toolkit a slug belongs to: the longest toolkit key that prefixes it.

    Toolkit keys nest (`reddit` / `reddit_ads`), so a plain `startswith` would let
    `REDDIT_ADS_CREATE_POST` resolve to `reddit`. Pass every toolkit known to the provider, not only
    the connected ones, then check the owner is connected: an unconnected nested toolkit's tool must
    not fall through to its parent.
    """
    upper = slug.strip().upper()
    best: str | None = None
    for key in toolkits:
        prefix = key.upper() + "_"
        if upper.startswith(prefix) and (best is None or len(key) > len(best)):
            best = key
    return best


# --------------------------------------------------------------------------------------------
# Process-wide provider
# --------------------------------------------------------------------------------------------

_provider: ConnectorProvider | None = None


def get_provider() -> ConnectorProvider:
    """The provider for this process: Composio when configured, otherwise the fake."""
    global _provider
    if _provider is None:
        settings = get_settings()
        if settings.composio_configured:
            from .composio_provider import ComposioProvider

            _provider = ComposioProvider(api_key=settings.composio_api_key or "")
        elif os.getenv("CONNECTORS_DEMO", "").strip().lower() in {"1", "true", "yes"}:
            from .demo_provider import DemoProvider

            _provider = DemoProvider()
        else:
            from .fake_provider import FakeProvider

            _provider = FakeProvider()
    return _provider


def set_provider(provider: ConnectorProvider | None) -> ConnectorProvider | None:
    """Replace the process provider (tests). Returns the previous one; None resets to settings."""
    global _provider
    previous, _provider = _provider, provider
    return previous
