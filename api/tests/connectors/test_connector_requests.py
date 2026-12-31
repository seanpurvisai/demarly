"""Connector requests close once their app is connected, over REST and against Postgres."""

from __future__ import annotations

import asyncio
from uuid import UUID

import pytest

from demarly.features.connectors import approvals, service
from demarly.features.connectors.demo_provider import DemoProvider
from demarly.features.connectors.jobs import expire_approvals
from demarly.features.connectors.provider import ConnectionCheck, ConnectStart, set_provider
from demarly.features.connectors.tools import (
    RequestArgs,
    ResultArgs,
    connectors_request,
    connectors_result,
)

from .conftest import RETURN_URL


async def _ask(ctx, toolkit: str = "crm", description: str | None = None) -> dict:
    return await connectors_request(ctx, RequestArgs(toolkit=toolkit, description=description, reason="Need it."))


async def _connect(client, toolkit: str = "crm") -> dict:
    res = await client.post("/api/connectors/connections", json={"toolkit": toolkit, "return_url": RETURN_URL})
    assert res.status_code == 201
    return res.json()["connection"]


async def _statuses(db) -> dict[str, str]:
    return {r["public_id"]: r["status"] for r in await db.fetch("SELECT public_id, status FROM approvals")}


async def test_connecting_resolves_only_matching_requests(client, make_link, ctx_for, other_tenant, db):
    first, second = ctx_for(await make_link()), ctx_for(await make_link())
    theirs = ctx_for(await make_link(tenant_id=other_tenant))
    mine = [(await _ask(first))["request_id"], (await _ask(second))["request_id"]]
    unrelated = [
        (await _ask(first, "mail"))["request_id"],
        (await connectors_request(first, RequestArgs(description="a CRM", reason="r")))["request_id"],
        (await _ask(theirs))["request_id"],
    ]

    await _connect(client)

    statuses = await _statuses(db)
    assert [statuses[i] for i in mine] == ["executed", "executed"]
    assert [statuses[i] for i in unrelated] == ["pending"] * 3
    outcome = await connectors_result(first, ResultArgs(request_id=mine[0]))
    assert outcome["result"] == {"acknowledged": True, "toolkit": "crm", "connected": True}
    pending = (await client.get("/api/approvals?status=pending")).json()
    assert {a["public_id"] for a in pending} == set(unrelated[:2])
    assert await db.fetchval("SELECT count(*) FROM link_grants") == 0


async def test_confirmation_resolves_the_request(client, make_link, ctx_for, fake_provider, monkeypatch):
    state = {"status": "pending"}

    async def start(tenant_id, toolkit, *, callback_url):
        return ConnectStart(
            provider_connection_id="remote-1", status="pending", redirect_url="https://provider.example/sign-in"
        )

    async def check(tenant_id, provider_connection_id):
        return ConnectionCheck(state["status"])

    monkeypatch.setattr(fake_provider, "start_connection", start)
    monkeypatch.setattr(fake_provider, "check_connection", check)
    ctx = ctx_for(await make_link())
    asked = await _ask(ctx)
    connection = await _connect(client)
    url = f"/api/connectors/connections/{connection['id']}/confirm"

    assert (await client.post(url)).json()["status"] == "pending"
    assert (await connectors_result(ctx, ResultArgs(request_id=asked["request_id"])))["status"] == "pending"
    state["status"] = "active"
    assert (await client.post(url)).status_code == 200
    assert (await connectors_result(ctx, ResultArgs(request_id=asked["request_id"])))["status"] == "executed"


async def test_connected_app_gets_no_stale_card(client, make_link, ctx_for, db):
    ctx = ctx_for(await make_link())
    connection = await _connect(client)
    response = await _ask(ctx)
    assert response["status"] == "connected" and "request_id" not in response
    assert await _statuses(db) == {}

    # An explicit ask about a connected app is the owner's to answer.
    wanted = await _ask(ctx, description="Creating deals")
    assert (await client.post(f"/api/connectors/connections/{connection['id']}/confirm")).status_code == 200
    await expire_approvals()
    assert await _statuses(db) == {wanted["request_id"]: "pending"}


@pytest.mark.parametrize("path", ["confirm", "sweep"])
async def test_leftover_requests_are_healed(client, make_link, ctx_for, tenant, db, path):
    link = await make_link()
    connection = await _connect(client)
    stale = await approvals.create_approval(
        tenant, kind="connector_request", title="Connect CRM", payload={"toolkit": "crm"}, link_id=link["id"]
    )
    await db.execute("UPDATE approvals SET created_at = now() - interval '1 hour' WHERE id = $1", UUID(stale["id"]))
    if path == "confirm":
        await client.post(f"/api/connectors/connections/{connection['id']}/confirm")
    else:
        await expire_approvals()
    assert await _statuses(db) == {stale["public_id"]: "executed"}


async def test_parallel_and_expired_requests(make_link, ctx_for, db):
    ctx = ctx_for(await make_link())
    results = await asyncio.gather(*(_ask(ctx) for _ in range(8)))
    [first] = {r["request_id"] for r in results}
    assert await _statuses(db) == {first: "pending"}

    await db.execute("UPDATE approvals SET expires_at = now() - interval '1 minute'")
    again = await _ask(ctx)
    assert again["request_id"] != first and "duplicate" not in again
    assert await _statuses(db) == {first: "expired", again["request_id"]: "pending"}


async def test_legacy_alias_reuses_and_completes_one_card(connect, make_link, ctx_for, db, tenant):
    set_provider(DemoProvider())
    link = await make_link()
    ctx = ctx_for(link)
    legacy = await approvals.create_approval(
        tenant, kind="connector_request", title="Connect Drive", payload={"toolkit": "google_drive"}, link_id=link["id"]
    )
    for key in ("googledrive", "google_drive"):
        assert await _ask(ctx, key) == {"status": "pending", "request_id": legacy["public_id"], "duplicate": True}
    await connect("googledrive")
    assert await _statuses(db) == {legacy["public_id"]: "executed"}


async def test_activation_and_cards_commit_together(connect, make_link, ctx_for, db, tenant, monkeypatch):
    ctx = ctx_for(await make_link())
    setup = await _ask(ctx)
    write = await approvals.create_approval(
        tenant, kind="connector_write", title="Create deal", payload={"toolkit": "crm", "tool": "CRM_CREATE_DEAL"}
    )
    begin, publishing, resume = asyncio.Event(), asyncio.Event(), asyncio.Event()
    publish = service._publish_connection

    async def pause_publication(tenant_id, row):
        await publish(tenant_id, row)
        publishing.set()
        await resume.wait()

    async def activate():
        await begin.wait()
        return await connect("crm")

    monkeypatch.setattr(service, "_publish_connection", pause_publication)
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        activation = tasks.create_task(activate())
        # This transaction starts first but files its capability request after activation.
        async with db.transaction():
            await db.fetchval("SELECT now()")
            begin.set()
            await publishing.wait()
            current = await service.get_connection_by_toolkit(tenant, "crm")
            assert current["status"] == "pending"
            assert not await db.fetchval(
                "SELECT pg_try_advisory_xact_lock(hashtextextended($1, 0))", f"connector_request:{tenant}"
            )
            resume.set()
            await activation
            capability = await _ask(ctx, description="Create deals")

    await expire_approvals()
    assert await _statuses(db) == {
        setup["request_id"]: "executed",
        capability["request_id"]: "pending",
        write["public_id"]: "pending",
    }
    assert await db.fetchval("SELECT count(*) FROM link_grants") == 0


@pytest.mark.parametrize("change", ["restart", "disconnect"])
async def test_stale_oauth_poll(client, make_link, ctx_for, db, fake_provider, monkeypatch, change):
    ctx = ctx_for(await make_link())
    setup = await _ask(ctx)
    ids = iter(("first", "replacement"))

    async def start(tenant_id, toolkit, *, callback_url):
        return ConnectStart(next(ids), "pending")

    monkeypatch.setattr(fake_provider, "start_connection", start)
    connection = await _connect(client)
    url = f"/api/connectors/connections/{connection['id']}"

    async def check(tenant_id, provider_connection_id):
        assert provider_connection_id == "first"
        # The owner acts while the old provider check is in flight.
        if change == "restart":
            restarted = await _connect(client)
            assert restarted["id"] == connection["id"]
        else:
            assert (await client.delete(url)).status_code == 204
        return ConnectionCheck("active", account_label="old account")

    monkeypatch.setattr(fake_provider, "check_connection", check)
    async with asyncio.timeout(5):
        response = await client.post(f"{url}/confirm")
    if change == "restart":
        assert response.status_code == 200 and response.json()["status"] == "pending"
        assert response.json()["account_label"] is None
        assert await db.fetchval("SELECT composio_connection_id FROM tenant_connections") == "replacement"
    else:
        assert response.status_code == 404
    await expire_approvals()
    assert await _statuses(db) == {setup["request_id"]: "pending"}


async def test_reactivation_uses_new_connection_time(client, fake_provider, monkeypatch, make_link, ctx_for, db):
    ctx = ctx_for(await make_link())
    connection = await _connect(client)
    url = f"/api/connectors/connections/{connection['id']}/confirm"
    statuses = iter(("expired", "active", "active"))

    async def check(tenant_id, provider_connection_id):
        return ConnectionCheck(next(statuses))

    monkeypatch.setattr(fake_provider, "check_connection", check)
    assert (await client.post(url)).json()["status"] == "needs_sign_in"
    assert await db.fetchval("SELECT connected_at FROM tenant_connections") is None
    setup = await _ask(ctx)
    reconnected = (await client.post(url)).json()
    assert reconnected["connected_at"] and reconnected["connected_at"] != connection["connected_at"]
    capability = await _ask(ctx, description="Create deals")
    assert (await client.post(url)).json()["connected_at"] == reconnected["connected_at"]
    await expire_approvals()
    assert await _statuses(db) == {setup["request_id"]: "executed", capability["request_id"]: "pending"}


async def test_card_failure_rolls_back_activation(connect, make_link, ctx_for, db, tenant, monkeypatch):
    setup = await _ask(ctx_for(await make_link()))

    async def fail_publish(tenant_id, row):
        raise RuntimeError("publication failed")

    monkeypatch.setattr(approvals, "_publish", fail_publish)
    with pytest.raises(RuntimeError, match="publication failed"):
        await connect("crm")
    current = await service.get_connection_by_toolkit(tenant, "crm")
    assert current["status"] == "pending" and current["connected_at"] is None
    assert await _statuses(db) == {setup["request_id"]: "pending"}


async def test_confirm_legacy_alias_for_existing_connection(connect, make_link, principal, tenant):
    set_provider(DemoProvider())
    await connect("googledrive")
    link = await make_link()
    legacy = await approvals.create_approval(
        tenant, kind="connector_request", title="Drive access", payload={"toolkit": "google_drive"}, link_id=link["id"]
    )
    outcome = await approvals.decide_approval(tenant, UUID(legacy["id"]), approve=True, decided_by=principal.user_id)
    assert outcome["result"]["connected"] is True
