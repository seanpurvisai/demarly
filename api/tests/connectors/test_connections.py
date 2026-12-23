"""Connections REST (API-wave1 §3): provider info, toolkits, connect, confirm, tools and modes, delete."""

from __future__ import annotations

from uuid import UUID, uuid4

from demarly.events import subscription
from demarly.features.connectors import service
from demarly.features.connectors.catalog import CATALOG, FEATURED
from demarly.features.connectors.fake_provider import FakeProvider
from demarly.features.connectors.provider import ConnectionCheck, ConnectStart, set_provider

RETURN_URL = "http://127.0.0.1:3100/connectors"
CONNECTION_KEYS = {
    "id",
    "toolkit",
    "name",
    "logo_url",
    "status",
    "account_label",
    "tool_mode",
    "tools",
    "connected_at",
    "last_used_at",
    "created_at",
}


async def test_provider_info_and_toolkits(client):
    info = (await client.get("/api/connectors/provider")).json()
    assert info["name"] == "fake" and info["configured"] is False and info["note"]
    toolkits = (await client.get("/api/connectors/toolkits")).json()
    assert {t["key"] for t in toolkits if t["available"]} == {"mail", "calendar", "tasks", "crm"}
    assert len(toolkits) == len({t["key"] for t in toolkits}) == 94
    assert {t["category"] for t in toolkits} == {t.category for t in CATALOG}
    assert {t.category for t in await FakeProvider().list_toolkits()} <= {t.category for t in CATALOG}
    assert set(toolkits[0]) == {
        "key", "name", "description", "category", "logo_url", "auth", "connection_id", "available", "featured",
    }
    assert {t["key"] for t in toolkits if t["featured"]} == set(FEATURED)
    assert toolkits[0]["connection_id"] is None
    matches = (await client.get("/api/connectors/toolkits?q=calendar")).json()
    assert {"calendar", "googlecalendar"} <= {t["key"] for t in matches}
    assert "github" not in {t["key"] for t in matches}


def test_static_catalogue():
    assert len({t.key for t in CATALOG}) == len(CATALOG) == 90
    assert all(t.name and t.category and t.description for t in CATALOG)
    assert all(t.logo_url == f"https://logos.composio.dev/api/{t.key}" for t in CATALOG)


async def test_unavailable_app_explains_setup(client):
    res = await client.post("/api/connectors/connections", json={"toolkit": "gmail", "return_url": RETURN_URL})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "composio_key_required"
    assert ".env.example" in res.json()["error"]["message"]
    assert (await client.get("/api/connectors/connections")).json() == []


async def test_connect_fake_app_is_instant(client, event_hub, tenant):
    async with subscription(tenant, ["tenant"]) as sub:
        res = await client.post("/api/connectors/connections", json={"toolkit": "mail", "return_url": RETURN_URL})
        assert res.status_code == 201
        body = res.json()
        event = await sub.get(timeout=5)
        while event.event != "connection":
            event = await sub.get(timeout=5)
    assert body["redirect_url"] is None
    conn = body["connection"]
    assert set(conn) == CONNECTION_KEYS
    assert conn["status"] == "connected" and conn["toolkit"] == "mail" and conn["name"] == "Mail (built-in)"
    assert conn["tool_mode"] == "read_write" and conn["tools"] is None and conn["connected_at"]
    assert event.payload["connection"]["id"] == conn["id"]

    listed = (await client.get("/api/connectors/connections")).json()
    assert [c["id"] for c in listed] == [conn["id"]]
    toolkits = {t["key"]: t for t in (await client.get("/api/connectors/toolkits")).json()}
    assert toolkits["mail"]["connection_id"] == conn["id"]

    again = await client.post("/api/connectors/connections", json={"toolkit": "mail", "return_url": RETURN_URL})
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_connected"
    unknown = await client.post("/api/connectors/connections", json={"toolkit": "nope", "return_url": RETURN_URL})
    assert unknown.status_code == 404
    bad_url = await client.post("/api/connectors/connections", json={"toolkit": "crm", "return_url": "javascript:x"})
    assert bad_url.status_code == 400


class RedirectProvider(FakeProvider):
    """Behaves like an OAuth provider: connect returns a redirect, confirm reports active later."""

    def __init__(self) -> None:
        self.callbacks: list[str] = []
        self.active = False

    async def start_connection(self, tenant_id, toolkit, *, callback_url):
        self.callbacks.append(callback_url)
        return ConnectStart(provider_connection_id="ca_1", status="pending", redirect_url="https://auth.example/x")

    async def check_connection(self, tenant_id, provider_connection_id):
        return ConnectionCheck(status="active" if self.active else "pending", account_label="me@corp.example")


async def test_oauth_return_url_and_confirm_polling(client):
    provider = RedirectProvider()
    previous = set_provider(provider)
    try:
        res = await client.post(
            "/api/connectors/connections", json={"toolkit": "crm", "return_url": RETURN_URL + "?tab=apps"}
        )
        body = res.json()
        conn_id = body["connection"]["id"]
        assert body["redirect_url"] == "https://auth.example/x"
        assert body["connection"]["status"] == "pending" and body["connection"]["connected_at"] is None
        assert provider.callbacks == [f"{RETURN_URL}?tab=apps&connection={conn_id}"]

        still = (await client.post(f"/api/connectors/connections/{conn_id}/confirm")).json()
        assert still["status"] == "pending"
        provider.active = True
        done = (await client.post(f"/api/connectors/connections/{conn_id}/confirm")).json()
        assert done["status"] == "connected" and done["account_label"] == "me@corp.example" and done["connected_at"]
    finally:
        set_provider(previous)


async def test_tools_listing_and_modes(client, connect):
    conn = await connect("mail")
    url = f"/api/connectors/connections/{conn['id']}/tools"
    tools = (await client.get(url)).json()
    assert set(tools[0]) == {"slug", "name", "description", "risk", "enabled"}
    by_slug = {t["slug"]: t for t in tools}
    assert [t["risk"] for t in tools] == sorted((t["risk"] for t in tools), key=["read", "write", "destructive"].index)
    assert by_slug["MAIL_LIST_MESSAGES"]["enabled"] and by_slug["MAIL_SEND_EMAIL"]["enabled"]
    assert not by_slug["MAIL_DELETE_MESSAGE"]["enabled"]  # destructive tools are never enabled in bulk

    read = (await client.put(url, json={"mode": "read"})).json()
    assert read["tool_mode"] == "read" and read["tools"] is None
    by_slug = {t["slug"]: t for t in (await client.get(url)).json()}
    assert by_slug["MAIL_LIST_MESSAGES"]["enabled"] and not by_slug["MAIL_SEND_EMAIL"]["enabled"]

    custom = (
        await client.put(url, json={"mode": "custom", "tools": ["mail_delete_message", "MAIL_GET_MESSAGE"]})
    ).json()
    assert custom["tool_mode"] == "custom" and custom["tools"] == ["MAIL_DELETE_MESSAGE", "MAIL_GET_MESSAGE"]
    enabled = sorted(t["slug"] for t in (await client.get(url)).json() if t["enabled"])
    assert enabled == ["MAIL_DELETE_MESSAGE", "MAIL_GET_MESSAGE"]

    bad = await client.put(url, json={"mode": "custom", "tools": ["CRM_LIST_CONTACTS"]})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "unknown_tool"
    assert (await client.put(url, json={"mode": "custom"})).status_code == 400
    assert (await client.put(url, json={"mode": "everything"})).status_code == 422


async def test_delete_connection_removes_its_grants(client, connect, grant, make_link, db, tenant):
    conn = await connect("mail")
    link = await make_link()
    await grant(link, "mail", "read_write")
    assert (await client.delete(f"/api/connectors/connections/{conn['id']}")).status_code == 204
    assert (await client.get("/api/connectors/connections")).json() == []
    assert await db.fetchval("SELECT count(*) FROM link_grants WHERE tenant_id = $1", tenant) == 0
    assert (await client.delete(f"/api/connectors/connections/{conn['id']}")).status_code == 404


async def test_another_tenants_connection_is_unreachable(client, connect, other_tenant):
    theirs = await connect("mail", tenant_id=other_tenant)
    assert all(t["connection_id"] is None for t in (await client.get("/api/connectors/toolkits")).json())
    assert (await client.get("/api/connectors/connections")).json() == []
    for method, path in [
        ("post", f"/api/connectors/connections/{theirs['id']}/confirm"),
        ("get", f"/api/connectors/connections/{theirs['id']}/tools"),
        ("delete", f"/api/connectors/connections/{theirs['id']}"),
    ]:
        assert (await getattr(client, method)(path)).status_code == 404
    res = await client.put(f"/api/connectors/connections/{theirs['id']}/tools", json={"mode": "read"})
    assert res.status_code == 404
    # Still there, still theirs, unchanged.
    row = await service.get_connection_row(other_tenant, UUID(theirs["id"]))
    assert row is not None and row["metadata"]["tool_mode"] == "read_write"
    assert (await client.get(f"/api/connectors/connections/{uuid4()}/tools")).status_code == 404


async def test_fake_state_is_per_tenant(connect, tenant, other_tenant, fake_provider):
    await connect("tasks")
    await connect("tasks", tenant_id=other_tenant)
    tools = {t.slug: t for t in await fake_provider.list_tools("tasks")}
    created = await fake_provider.execute(
        tenant, tools["TASKS_CREATE_TASK"], {"title": "Mine"}, provider_connection_id=None
    )
    assert created.successful
    mine = await fake_provider.execute(tenant, tools["TASKS_LIST_TASKS"], {}, provider_connection_id=None)
    theirs = await fake_provider.execute(other_tenant, tools["TASKS_LIST_TASKS"], {}, provider_connection_id=None)
    assert "Mine" in [t["title"] for t in mine.data["tasks"]]
    assert "Mine" not in [t["title"] for t in theirs.data["tasks"]]
