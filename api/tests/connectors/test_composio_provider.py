"""ComposioProvider mapping logic against a stubbed SDK client (no network, no API key).

The stub mirrors the attribute paths of composio 0.35: `toolkits.list`, `auth_configs.list/create`,
`connected_accounts.link/get/list/delete`, `tools.get_raw_composio_tools/execute`.
"""

from __future__ import annotations

from types import SimpleNamespace as NS
from typing import Any
from uuid import uuid4

import pytest

from demarly.features.connectors.catalog import CATALOG
from demarly.features.connectors.composio_provider import (
    ComposioProvider,
    classify_risk,
    map_tool,
    map_toolkit,
)
from demarly.features.connectors.provider import ProviderError, ToolInfo, set_provider


class ComposioMultipleConnectedAccountsError(Exception):
    pass


class NotFoundError(Exception):
    status_code = 404


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def record(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.calls.append((name, args, kwargs))


def make_client(rec: Recorder, **over: Any) -> Any:
    def toolkits_list(**kw):
        rec.record("toolkits.list", **kw)
        return NS(
            items=[
                {
                    "slug": "gmail",
                    "name": "Gmail",
                    "auth_schemes": ["OAUTH2"],
                    "no_auth": False,
                    "meta": {
                        "description": "Email by Google",
                        "logo": "https://logo/gmail.png",
                        "categories": [{"id": "c", "name": "Communication"}],
                    },
                },
                NS(
                    slug="hackernews",
                    name="Hacker News",
                    auth_schemes=[],
                    no_auth=True,
                    composio_managed_auth_schemes=None,
                    meta=NS(description="News", logo="", categories=[]),
                ),
                {"slug": "openai", "name": "OpenAI", "auth_schemes": ["API_KEY"], "meta": {"categories": []}},
            ]
        )

    def auth_list(**kw):
        rec.record("auth_configs.list", **kw)
        return NS(items=over.get("auth_items", [NS(id="ac_1", is_disabled=False)]))

    def auth_create(toolkit, options):
        rec.record("auth_configs.create", toolkit, options)
        return NS(id="ac_new")

    def link(user_id, auth_config_id, **kw):
        rec.record("connected_accounts.link", user_id, auth_config_id, **kw)
        if over.get("link_raises"):
            raise over["link_raises"]
        return NS(id="ca_123", status="INITIATED", redirect_url="https://connect.composio.dev/link/x")

    def ca_get(account_id):
        rec.record("connected_accounts.get", account_id)
        if over.get("get_raises"):
            raise over["get_raises"]
        return over.get(
            "account", NS(id=account_id, status="ACTIVE", user_id=over.get("owner"), alias="work", is_disabled=False)
        )

    def ca_list(**kw):
        rec.record("connected_accounts.list", **kw)
        return NS(items=[NS(id="ca_existing", alias=None)])

    def ca_delete(account_id):
        rec.record("connected_accounts.delete", account_id)
        if over.get("delete_raises"):
            raise over["delete_raises"]

    def raw_tools(**kw):
        rec.record("tools.get_raw_composio_tools", **kw)
        return over.get(
            "tools",
            [
                {
                    "slug": "GMAIL_FETCH_EMAILS",
                    "name": "Fetch emails",
                    "description": "Fetch",
                    "tags": ["readOnlyHint"],
                    "toolkit": {"slug": "gmail"},
                    "input_parameters": {"type": "object", "properties": {}},
                },
                {
                    "slug": "GMAIL_SEND_EMAIL",
                    "name": "Send email",
                    "description": "Send",
                    "tags": ["openWorldHint"],
                    "toolkit": {"slug": "gmail"},
                    "input_parameters": {},
                },
                {
                    "slug": "GMAIL_DELETE_MESSAGE",
                    "name": "Delete",
                    "description": "",
                    "tags": ["destructiveHint"],
                    "toolkit": {"slug": "gmail"},
                },
                {
                    "slug": "GMAIL_SECRET_THING",
                    "name": "Hidden",
                    "tags": ["mcpIgnore", "readOnlyHint"],
                    "toolkit": {"slug": "gmail"},
                },
                {
                    "slug": "GMAIL_OLD",
                    "name": "Old",
                    "tags": ["readOnlyHint"],
                    "is_deprecated": True,
                    "toolkit": {"slug": "gmail"},
                },
                {"slug": "GMAILX_OTHER", "name": "Other", "tags": ["readOnlyHint"], "toolkit": {"slug": "gmailx"}},
            ],
        )

    def execute(slug, arguments, **kw):
        rec.record("tools.execute", slug, arguments, **kw)
        if over.get("execute_raises"):
            raise over["execute_raises"]
        return over.get("execute_result", {"successful": True, "data": {"id": "m1"}, "error": None})

    return NS(
        toolkits=NS(list=toolkits_list),
        auth_configs=NS(list=auth_list, create=auth_create),
        connected_accounts=NS(link=link, get=ca_get, list=ca_list, delete=ca_delete),
        tools=NS(get_raw_composio_tools=raw_tools, execute=execute),
    )


def provider_with(rec: Recorder, **over: Any) -> ComposioProvider:
    return ComposioProvider(api_key="test-key", client=make_client(rec, **over))


# --- pure mapping ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("slug", "tags", "risk"),
    [
        ("X_LIST", ["readOnlyHint"], "read"),
        ("X_LIST", ["readOnlyHint", "destructiveHint"], "destructive"),
        ("X_SEND", ["updateHint"], "write"),
        ("X_SEND", ["createHint", "readOnlyHint"], "write"),
        ("X_SEND", ["writeOnlyHint"], "write"),
        ("X_ANY", ["mcpIgnore", "readOnlyHint"], "hidden"),
        ("X_GET_THING", [], "write"),  # unknown means write
        ("X_GET_THING", None, "write"),
        ("X_DELETE_THING", ["openWorldHint"], "destructive"),
        ("LINEAR_RUN_QUERY_OR_MUTATION", ["readOnlyHint"], "destructive"),
        ("GOOGLEBIGQUERY_QUERY", ["readOnlyHint"], "write"),
    ],
)
def test_classify_risk(slug, tags, risk):
    assert classify_risk(slug, tags) == risk


def test_map_toolkit_shapes():
    gmail = map_toolkit(
        {
            "slug": "gmail",
            "name": "Gmail",
            "auth_schemes": ["OAUTH2"],
            "meta": {"description": "d", "logo": "L", "categories": [{"name": "Communication"}]},
        }
    )
    assert (gmail.key, gmail.name, gmail.category, gmail.logo_url, gmail.auth) == (
        "gmail",
        "Gmail",
        "communication",
        "L",
        "oauth",
    )
    assert map_toolkit(NS(slug="hn", name="HN", no_auth=True, auth_schemes=None, meta=None)).auth == "none"
    assert map_toolkit({"slug": "k", "auth_schemes": ["API_KEY"], "meta": {}}).auth == "api_key"


def test_map_tool_drops_hidden_and_deprecated():
    assert map_tool({"slug": "A_B", "tags": ["mcpIgnore"]}) is None
    assert map_tool({"slug": "A_B", "tags": ["readOnlyHint"], "is_deprecated": True}) is None
    assert map_tool({"name": "no slug"}) is None
    tool = map_tool(
        {
            "slug": "gmail_fetch",
            "name": "Fetch",
            "human_description": "Human",
            "description": "Raw",
            "tags": ["readOnlyHint"],
            "toolkit": {"slug": "GMAIL"},
            "input_parameters": {"a": 1},
        }
    )
    assert tool == ToolInfo("GMAIL_FETCH", "gmail", "Fetch", "Human", "read", {"a": 1})


# --- provider calls ----------------------------------------------------------------------------


async def test_list_toolkits_filters_and_caches():
    rec = Recorder()
    provider = provider_with(rec)
    assert [t.key for t in await provider.list_toolkits(None)] == ["gmail", "hackernews", "openai"]
    assert [t.key for t in await provider.list_toolkits("mail")] == ["gmail"]
    assert [c[0] for c in rec.calls].count("toolkits.list") == 1
    assert (await provider.get_toolkit("openai")).auth == "api_key"


async def test_composio_catalogue_merges_pages_and_connects_unlisted_curated_app(client):
    sdk = make_client(Recorder())
    def list_page(*, cursor, **kwargs):
        if cursor:
            return NS(items=[
                {"slug": "extra", "name": "Extra", "auth_schemes": ["API_KEY"]},
                {"slug": "pipeline", "name": "Pipeline", "meta": {"categories": [{"name": "sales"}]}},
                {"slug": "metrics", "name": "Metrics", "meta": {"categories": [{"name": "analytics"}]}},
            ])
        return NS(items=[{"slug": "gmail", "name": "Gmail"}], next_cursor="second")

    sdk.toolkits.list = list_page
    previous = set_provider(ComposioProvider(api_key="test", client=sdk))
    try:
        apps = (await client.get("/api/connectors/toolkits")).json()
        assert len(apps) == len({t["key"] for t in apps}) == 93
        assert all(t["available"] for t in apps)
        assert {t["category"] for t in apps} == {t.category for t in CATALOG}
        by_key = {t["key"]: t for t in apps}
        assert by_key["pipeline"]["category"] == "CRM and sales"
        assert by_key["metrics"]["category"] == "Analytics"
        extra = by_key["extra"]
        assert extra["auth"] == "api_key" and not extra["featured"]
        response = await client.post("/api/connectors/connections", json={
            "toolkit": "google_drive", "return_url": "http://localhost/connectors",
        })
        assert response.status_code == 201
        assert response.json()["connection"]["toolkit"] == "googledrive"
    finally:
        set_provider(previous)


async def test_start_connection_uses_tenant_as_user_and_link():
    rec = Recorder()
    tenant = uuid4()
    started = await provider_with(rec).start_connection(tenant, "gmail", callback_url="http://x/c?connection=1")
    assert started.provider_connection_id == "ca_123"
    assert started.status == "pending"
    assert started.redirect_url == "https://connect.composio.dev/link/x"
    _, args, kwargs = next(c for c in rec.calls if c[0] == "connected_accounts.link")
    assert args == (str(tenant), "ac_1")
    assert kwargs == {"callback_url": "http://x/c?connection=1"}
    assert ("auth_configs.list", (), {"toolkit_slug": "gmail"}) in rec.calls


async def test_start_connection_creates_a_managed_auth_config_when_none():
    rec = Recorder()
    await provider_with(rec, auth_items=[NS(id="ac_off", is_disabled=True)]).start_connection(
        uuid4(), "gmail", callback_url="http://x"
    )
    assert ("auth_configs.create", ("gmail", {"type": "use_composio_managed_auth"}), {}) in rec.calls


async def test_start_connection_adopts_an_existing_active_account():
    rec = Recorder()
    provider = provider_with(rec, link_raises=ComposioMultipleConnectedAccountsError("exists"))
    started = await provider.start_connection(uuid4(), "gmail", callback_url="http://x")
    assert (started.provider_connection_id, started.status, started.redirect_url) == ("ca_existing", "active", None)


async def test_start_connection_wraps_errors_without_details():
    rec = Recorder()
    provider = provider_with(rec, link_raises=RuntimeError("https://backend.composio.dev?api_key=SECRET"))
    with pytest.raises(ProviderError) as info:
        await provider.start_connection(uuid4(), "gmail", callback_url="http://x")
    assert "SECRET" not in str(info.value) and "composio.dev" not in str(info.value)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("ACTIVE", "active"),
        ("INITIATED", "pending"),
        ("INITIALIZING", "pending"),
        ("EXPIRED", "expired"),
        ("REVOKED", "expired"),
        ("INACTIVE", "expired"),
        ("FAILED", "error"),
        ("WEIRD", "error"),
    ],
)
async def test_check_connection_status_map(status, expected):
    tenant = uuid4()
    rec = Recorder()
    account = NS(id="ca_1", status=status, user_id=str(tenant), alias=None, is_disabled=False)
    check = await provider_with(rec, account=account).check_connection(tenant, "ca_1")
    assert check.status == expected


async def test_check_connection_refuses_another_tenants_account():
    rec = Recorder()
    account = NS(id="ca_1", status="ACTIVE", user_id=str(uuid4()), alias=None, is_disabled=False)
    check = await provider_with(rec, account=account).check_connection(uuid4(), "ca_1")
    assert check.status == "error"


async def test_check_and_delete_treat_404_as_gone():
    rec = Recorder()
    provider = provider_with(rec, get_raises=NotFoundError(), delete_raises=NotFoundError())
    assert (await provider.check_connection(uuid4(), "ca_1")).status == "expired"
    await provider.delete_connection(uuid4(), "ca_1")
    with pytest.raises(ProviderError):
        await provider_with(Recorder(), delete_raises=RuntimeError("boom")).delete_connection(uuid4(), "ca_1")


async def test_list_tools_maps_risk_and_filters():
    rec = Recorder()
    tools = await provider_with(rec).list_tools("gmail")
    assert [(t.slug, t.risk) for t in tools] == [
        ("GMAIL_DELETE_MESSAGE", "destructive"),
        ("GMAIL_FETCH_EMAILS", "read"),
        ("GMAIL_SEND_EMAIL", "write"),
    ]
    assert ("tools.get_raw_composio_tools", (), {"toolkits": ["gmail"], "limit": 1000}) in rec.calls


async def test_search_tools_passes_query_and_keeps_requested_toolkits():
    rec = Recorder()
    found = await provider_with(rec).search_tools("send an email", ["gmail"], limit=2)
    assert [t.slug for t in found] == ["GMAIL_FETCH_EMAILS", "GMAIL_SEND_EMAIL"]
    _, _, kwargs = rec.calls[-1]
    assert kwargs["search"] == "send an email" and kwargs["toolkits"] == ["gmail"]


async def test_execute_maps_success_and_failure():
    tenant = uuid4()
    tool = ToolInfo("GMAIL_SEND_EMAIL", "gmail", "Send", "", "write")
    rec = Recorder()
    ok = await provider_with(rec).execute(tenant, tool, {"to": "a"}, provider_connection_id="ca_9")
    assert ok.successful and ok.data == {"id": "m1"}
    assert rec.calls[-1] == (
        "tools.execute",
        ("GMAIL_SEND_EMAIL", {"to": "a"}),
        {"user_id": str(tenant), "dangerously_skip_version_check": True, "connected_account_id": "ca_9"},
    )
    bad = await provider_with(
        Recorder(), execute_result={"successful": False, "data": {}, "error": "Bad recipient"}
    ).execute(tenant, tool, {}, provider_connection_id=None)
    assert not bad.successful and bad.error == "Bad recipient"
    boom = await provider_with(Recorder(), execute_raises=RuntimeError("x-api-key: SECRET")).execute(
        tenant, tool, {}, provider_connection_id=None
    )
    assert not boom.successful and "SECRET" not in (boom.error or "")


def test_execution_client_has_no_retries():
    made: list[dict] = []

    def factory(**kwargs):
        made.append(kwargs)
        return NS()

    provider = ComposioProvider(api_key="k", client_factory=factory)
    provider._control()
    provider._executor()
    assert made == [{}, {"max_retries": 0, "timeout": 30}]
