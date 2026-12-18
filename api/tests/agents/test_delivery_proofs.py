import json
from uuid import UUID, uuid4

import httpx
import pytest

from demarly import net, secrets
from demarly.auth import Principal
from demarly.core import links
from demarly.features.agents import connect_service
from demarly.features.agents.connect_schemas import ConnectCreate
from tests.agents.test_connect import BASE, create, mint, tool


async def test_grok_upgrade_claims_schedule_on_same_link_and_inbox_proves_it(client, tenant, db):
    attempt = await create(client, "grok_bot")
    assert "demarly_register" in attempt["setup_message"]
    assert "every 10 minutes" in attempt["setup_message"]
    token = await mint(client, attempt)
    agent = (await tool(client, attempt, token, "demarly_register"))["agent_public_id"]
    path = f"{BASE}/{attempt['id']}"
    before = (await client.get(path)).json()
    card_path = f"/api/agents/{before['agent_id']}"
    upgrade = (await client.get(f"{card_path}/automatic-checking")).json()
    assert upgrade == before
    assert upgrade["delivery_mode"] == "checks_when_asked"
    assert agent in upgrade["setup_message"] and "demarly_register" not in upgrade["setup_message"]
    assert "webhook=null" in upgrade["setup_message"] and "include_active" not in upgrade["setup_message"]

    confirmed = await tool(client, attempt, token, "demarly_confirm_schedule", agent=agent, interval_seconds=600)
    schedule_id = confirmed["schedule_id"]
    assert confirmed["interval_seconds"] == 600
    pending = (await client.get(path)).json()
    assert pending["phase"] == "connected"
    assert pending["delivery_mode"] == "checks_on_schedule"
    assert pending["delivery_label"] == "Checks every 10 minutes"
    assert pending["delivery_verified_at"] is None and pending["schedule_check_in_at"] is None
    assert (await client.get(card_path)).json()["delivery_mode"] == "checks_on_schedule"
    assert (await tool(client, attempt, token, "handoff_inbox", agent=agent)) == {"items": [], "cursor": None}
    assert (await client.get(path)).json() == pending
    assert confirmed == await tool(
        client, attempt, token, "demarly_confirm_schedule", agent=agent, interval_seconds=600
    )
    assert (await client.get(path)).json() == pending

    assert await tool(client, attempt, token, "demarly_report_grok_wake", schedule_id=schedule_id, webhook=None) == {
        "status": "unavailable"
    }
    replay = await tool(client, attempt, token, "demarly_report_grok_wake", schedule_id=schedule_id, webhook=None)
    assert replay["error"]["code"] == "wake_report_unavailable"
    handoff = await client.post(
        "/api/handoffs", json={"agent_id": before["agent_id"], "title": "Pick up", "brief": "Work."}
    )
    assert handoff.status_code == 201, handoff.text
    inbox = await tool(client, attempt, token, "handoff_inbox", agent=agent, schedule_check_id=schedule_id)
    assert [item["id"] for item in inbox["items"]] == [handoff.json()["public_id"]]
    checked = (await client.get(path)).json()
    assert checked["delivery_verified_at"] == checked["schedule_check_in_at"]
    assert checked["delivery_verified_at"] is not None
    assert all(checked[k] == before[k] for k in ("agent_id", "link_id", "registered_at"))
    assert await db.fetchval("SELECT count(*) FROM connect_attempts WHERE tenant_id = $1", tenant) == 1
    await tool(client, attempt, token, "handoff_inbox", agent=agent, schedule_check_id=schedule_id)
    assert (await client.get(path)).json() == checked

    await db.execute(
        "UPDATE connect_attempts SET schedule_check_in_at = now() - interval '26 minutes' WHERE tenant_id = $1",
        tenant,
    )
    assert (await client.get(path)).json()["delivery_mode"] == "checks_when_asked"
    await tool(client, attempt, token, "handoff_inbox", agent=agent, schedule_check_id=schedule_id)
    assert (await client.get(path)).json()["delivery_mode"] == "checks_on_schedule"


async def test_grok_self_report_is_private_and_one_use_on_the_bound_link(
    client, tenant, other_tenant, db, monkeypatch
):
    sent = []
    url, key = "http://127.0.0.1:9031/private/self-report", "self-report-test-key"

    def receive(request):
        assert str(request.url) == url
        assert request.headers["authorization"] == f"Bearer {key}"
        sent.append(json.loads(request.content))
        return httpx.Response(200)

    monkeypatch.setattr(
        "demarly.adapters.mailbox.safe_client",
        lambda **options: net.safe_client(**options, transport=httpx.MockTransport(receive)),
    )
    attempt = await create(client, "grok_bot")
    token = await mint(client, attempt)
    agent = (await tool(client, attempt, token, "demarly_register"))["agent_public_id"]
    claimed = await tool(client, attempt, token, "demarly_confirm_schedule", agent=agent, interval_seconds=600)
    report = {"schedule_id": claimed["schedule_id"], "webhook": {"url": url, "key": key}}
    other = await create(client, "grok_bot")
    other_token = await mint(client, other)
    owner = await db.fetchval("SELECT owner_user_id FROM tenants WHERE id = $1", other_tenant)
    foreign = (await connect_service.create_attempt(
        Principal(owner, other_tenant, ""), ConnectCreate(product="grok_bot")
    )).model_dump(mode="json")
    _, foreign_token = await links.mint_token(other_tenant, UUID(foreign["link_id"]), name="Foreign Grok")
    for caller, credential in ((other, other_token), (foreign, foreign_token)):
        own_agent = (await tool(client, caller, credential, "demarly_register"))["agent_public_id"]
        own = await tool(
            client, caller, credential, "demarly_confirm_schedule", agent=own_agent, interval_seconds=600
        )
        assert own["schedule_id"] != claimed["schedule_id"]
        claim = await tool(client, caller, credential, "demarly_confirm_schedule", agent=agent, interval_seconds=600)
        assert claim["error"]["code"] == "grok_setup_unavailable"
        denied = await tool(client, caller, credential, "demarly_report_grok_wake", **report)
        assert denied["error"]["code"] == "wake_report_unavailable"
    foreign_agent = (await connect_service.get_attempt(other_tenant, UUID(foreign["id"]))).agent_id
    assert (await client.get(f"/api/agents/{foreign_agent}/automatic-checking")).status_code == 404
    assert not sent

    response = await tool(client, attempt, token, "demarly_report_grok_wake", **report)
    assert response == {"status": "testing"}
    assert len(sent) == 1 and sent[0]["kind"] == "verify" and sent[0]["agent"] == agent
    correlation = sent[0]["correlation"]
    path = f"{BASE}/{attempt['id']}"
    pending = await client.get(path)
    assert pending.json()["phase"] == "testing_wake"
    assert pending.json()["delivery_mode"] == "checks_on_schedule"
    assert all(value not in pending.text for value in (url, key, correlation))
    ciphertext = await db.fetchval(
        "SELECT routine_ciphertext FROM connect_attempts WHERE tenant_id = $1 AND id = $2",
        tenant,
        UUID(attempt["id"]),
    )
    assert url not in ciphertext and key not in ciphertext
    assert json.loads(secrets.decrypt(ciphertext)) == [url, key]
    for caller, credential in ((other, other_token), (foreign, foreign_token)):
        denied = await tool(client, caller, credential, "demarly_confirm_wake", correlation=correlation)
        assert denied["error"]["code"] == "wake_confirmation_unavailable"

    await tool(client, attempt, token, "handoff_inbox", agent=agent, schedule_check_id=claimed["schedule_id"])
    assert (await client.get(path)).json()["delivery_verified_at"] is not None
    assert await tool(client, attempt, token, "demarly_confirm_wake", correlation=correlation) == {"confirmed": True}
    assert (await client.get(path)).json()["delivery_mode"] == "wakes_on_handoff"
    replay = await tool(client, attempt, token, "demarly_confirm_wake", correlation=correlation)
    assert replay["error"]["code"] == "wake_confirmation_unavailable"
    replay = await tool(client, attempt, token, "demarly_report_grok_wake", **report)
    assert replay["error"]["code"] == "wake_report_unavailable"
    assert len(sent) == 1


async def test_grok_webhook_requires_live_one_use_link_correlation(
    client, tenant, other_tenant, db, monkeypatch, drain_jobs
):
    sent = []
    url = "http://127.0.0.1:9031/private/routine"
    key = "routine-key-for-test"
    status_code = 200

    def receive(request):
        assert str(request.url) == url
        assert request.headers["authorization"] == f"Bearer {key}"
        sent.append(json.loads(request.content))
        return httpx.Response(status_code)

    monkeypatch.setattr(
        "demarly.adapters.mailbox.safe_client",
        lambda **options: net.safe_client(**options, transport=httpx.MockTransport(receive)),
    )
    attempt = await create(client, "grok_bot")
    path = f"{BASE}/{attempt['id']}"
    token = await mint(client, attempt)
    assert (await client.post(f"{path}/wake", json={"url": url, "key": key})).status_code == 409
    agent = await tool(client, attempt, token, "demarly_register")

    owner = await db.fetchval("SELECT owner_user_id FROM tenants WHERE id = $1", other_tenant)
    foreign = await connect_service.create_attempt(
        Principal(owner, other_tenant, ""), ConnectCreate(product="grok_bot")
    )
    assert (await client.post(f"{BASE}/{foreign.id}/wake", json={"url": url, "key": key})).status_code == 404
    assert not sent

    tested = await client.post(f"{path}/wake", json={"url": url, "key": key})
    assert tested.status_code == 200, tested.text
    assert tested.json()["phase"] == "testing_wake"
    assert len(sent) == 1 and sent[0]["kind"] == "verify" and sent[0]["agent"] == agent["agent_public_id"]
    assert sent[0]["handoff"] is None
    correlation = sent[0]["correlation"]
    assert all(secret not in tested.text for secret in (url, key, correlation))
    ciphertext = await db.fetchval(
        "SELECT routine_ciphertext FROM connect_attempts WHERE tenant_id = $1 AND id = $2",
        tenant,
        UUID(attempt["id"]),
    )
    assert all(secret not in ciphertext for secret in (url, key))
    assert json.loads(secrets.decrypt(ciphertext)) == [url, key]
    assert (await client.get(f"/api/links/{attempt['link_id']}")).json()["wake"] is None
    assert (await client.post(f"{path}/wake", json={"url": url, "key": key})).status_code == 409

    other = await create(client, "grok_bot")
    other_token = await mint(client, other)
    await tool(client, other, other_token, "demarly_register")
    assert (await tool(client, other, other_token, "demarly_confirm_wake", correlation=correlation))["error"]
    assert (await tool(client, attempt, token, "demarly_confirm_wake", correlation=str(uuid4())))["error"]
    await tool(client, attempt, token, "demarly_whoami")
    assert (await client.get(path)).json()["phase"] == "testing_wake"
    assert await tool(client, attempt, token, "demarly_confirm_wake", correlation=correlation) == {"confirmed": True}
    assert (await tool(client, attempt, token, "demarly_confirm_wake", correlation=correlation))["error"]
    assert (await client.get(path)).json()["delivery_mode"] == "wakes_on_handoff"

    assigned = await client.post(
        "/api/handoffs", json={"agent_id": tested.json()["agent_id"], "title": "private", "brief": "private"}
    )
    assert assigned.status_code == 201
    await drain_jobs()
    assert sent[-1]["kind"] == "inbox_updated" and sent[-1]["handoff"] == assigned.json()["public_id"]
    assert "private" not in json.dumps(sent[-1])
    assert (await client.post(f"{path}/wake", json={"url": url, "key": key})).json()["phase"] == "testing_wake"
    fresh = sent[-1]["correlation"]
    assert fresh != correlation
    assert (await tool(client, attempt, token, "demarly_confirm_wake", correlation=correlation))["error"]
    await db.execute(
        "UPDATE connect_attempts SET delivery_check_expires_at = now() WHERE tenant_id = $1 AND id = $2",
        tenant,
        UUID(attempt["id"]),
    )
    assert (await tool(client, attempt, token, "demarly_confirm_wake", correlation=fresh))["error"]
    fallback = (await client.get(path)).json()
    assert (fallback["phase"], fallback["delivery_mode"], fallback["error_code"]) == (
        "connected",
        "checks_when_asked",
        "delivery_check_expired",
    )
    status_code = 401
    rejected = (await client.post(f"{path}/wake", json={"url": url, "key": key})).json()
    assert rejected["error_code"] == "routine_rejected"
    assert rejected["delivery_mode"] == "checks_when_asked"


@pytest.mark.parametrize("product", ["claude_duet", "muse", "grok_bot"])
async def test_scheduled_mode_requires_two_timed_inbox_calls(client, tenant, db, product):
    attempt = await create(client, product)
    path = f"{BASE}/{attempt['id']}"
    token = await mint(client, attempt)
    agent = (await tool(client, attempt, token, "demarly_register"))["agent_public_id"]
    assert (await client.get(path)).json()["delivery_mode"] == "checks_when_asked"
    assert (await client.post(f"{path}/delivery", json={"mode": "checks_on_schedule"})).status_code == 400
    schedule = (
        await client.post(f"{path}/delivery", json={"mode": "checks_on_schedule", "interval_seconds": 300})
    ).json()
    assert schedule["delivery_mode"] == "checks_when_asked"
    assert schedule["schedule_id"] and schedule["schedule_check_in_at"] is None
    await tool(client, attempt, token, "handoff_inbox", agent=agent)
    assert (await client.get(path)).json()["schedule_check_in_at"] is None
    forged = await tool(client, attempt, token, "handoff_inbox", agent=agent, schedule_check_id=str(uuid4()))
    assert forged["error"]["code"] == "schedule_unavailable"
    args = {"agent": agent, "schedule_check_id": schedule["schedule_id"]}
    await tool(client, attempt, token, "handoff_inbox", **args)
    first = (await client.get(path)).json()
    await tool(client, attempt, token, "handoff_inbox", **args)
    repeated = (await client.get(path)).json()
    assert first == repeated and first["schedule_check_in_at"]
    assert first["delivery_mode"] == "checks_when_asked"

    for seconds in (450, 300, 800):
        await db.execute(
            """
            UPDATE connect_attempts SET schedule_check_in_at = now() - make_interval(secs => $3)
            WHERE tenant_id = $1 AND id = $2
            """,
            tenant,
            UUID(attempt["id"]),
            seconds,
        )
        if seconds != 800:
            await tool(client, attempt, token, "handoff_inbox", **args)
        status = (await client.get(path)).json()
        assert status["delivery_mode"] == ("checks_on_schedule" if seconds == 300 else "checks_when_asked")
    assert status["error_code"] == "schedule_missed"
    fallback = (await client.post(f"{path}/delivery", json={"mode": "checks_when_asked"})).json()
    assert fallback["schedule_id"] is None
    assert (await tool(client, attempt, token, "handoff_inbox", **args))["error"]
