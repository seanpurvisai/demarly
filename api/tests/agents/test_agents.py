import asyncio
from uuid import UUID, uuid4

import pytest

from demarly import secrets
from demarly.adapters import base
from demarly.auth import Principal
from demarly.config import reset_settings
from demarly.events import TOPIC_TENANT, subscription
from demarly.features.agents import service
from demarly.features.agents.schemas import AgentCreate, Position
from demarly.testing import override_adapter

CARD_FIELDS = {
    "id",
    "public_id",
    "name",
    "title",
    "capabilities",
    "where",
    "adapter_type",
    "adapter_capabilities",
    "status",
    "link_id",
    "reports_to",
    "is_orchestrator",
}
AGENT_FIELDS = CARD_FIELDS | {
    "adapter_config", "position", "secret_names", "paused_at", "last_seen_at", "created_at", "product", "link_kind",
    "delivery_mode", "can_set_up_automatic_checking",
}


async def _create(client, name, **kwargs):
    response = await client.post("/api/agents", json={"name": name, "adapter_type": "mailbox", **kwargs})
    assert response.status_code == 201, response.text
    agent = response.json()
    assert set(agent) == AGENT_FIELDS
    return agent


async def test_agent_lifecycle_contract_activity_and_events(client, db, tenant, make_link, monkeypatch, request):
    monkeypatch.setenv("ORCHESTRATOR_NAME", "Test Relay")
    reset_settings()
    request.addfinalizer(reset_settings)
    results = await asyncio.gather(client.get("/api/agents"), client.get("/api/agents"))
    assert results[0].json() == results[1].json()
    (root,) = results[0].json()
    assert set(root) == AGENT_FIELDS
    assert (root["name"], root["is_orchestrator"], root["where"], root["reports_to"]) == (
        "Test Relay",
        True,
        "local_harness",
        None,
    )
    assert (await service.ensure_orchestrator(tenant))["id"] == UUID(root["id"])
    link = await make_link(kind="hermes")
    agent = await _create(
        client,
        "Research",
        title="Researcher",
        capabilities="Summarises docs",
        link_id=str(link["id"]),
        adapter_config={"endpoint": "https://example.com"},
    )
    agent_id = UUID(agent["id"])
    path = f"/api/agents/{agent_id}"
    assert agent["reports_to"] == root["id"]
    assert agent["where"] == "your_machine"
    assert (agent["product"], agent["link_kind"]) == ("hermes", "hermes")
    assert (root["product"], root["link_kind"]) == ("demarly", None)
    assert (await client.get(path)).json() == agent
    assert (await client.get("/api/agents")).json() == [root, agent]
    cards = await service.list_agent_cards(tenant)
    assert len(cards) == 2
    assert cards[1].model_dump(mode="json") == {key: agent[key] for key in CARD_FIELDS}
    behind_link = await service.agents_for_link(tenant, link["id"])
    assert [row["id"] for row in behind_link] == [agent_id]
    assert (await service.get_agent(tenant, agent_id))["adapter_config"] == agent["adapter_config"]

    updated = await client.patch(path, json={"name": "Writer", "title": "", "link_id": None, "adapter_config": {}})
    assert updated.status_code == 200, updated.text
    assert updated.json() == {
        **agent,
        "name": "Writer",
        "title": "",
        "link_id": None,
        "link_kind": None,
        "product": "custom",
        "adapter_config": {},
        "where": "cloud",
    }
    async with subscription(tenant, [TOPIC_TENANT]) as sub:
        await service.set_agent_status(tenant, agent_id, "working")
        event = await asyncio.wait_for(sub.get(), 3)
        assert event.event == "agent"
        assert event.payload == {"agent": {**updated.json(), "status": "working"}}
    pause = await client.post(f"{path}/pause")
    assert pause.status_code == 200, pause.text
    assert pause.json()["status"] == "paused"
    assert pause.json()["paused_at"]
    assert (await client.post(f"{path}/pause")).json()["paused_at"] == pause.json()["paused_at"]
    resume = await client.post(f"{path}/resume")
    assert resume.status_code == 200, resume.text
    assert (resume.json()["status"], resume.json()["paused_at"]) == ("ready", None)
    assert (await client.post(f"{path}/resume")).json() == resume.json()
    position = {"x": -5.25, "y": 10}
    placed = await client.put("/api/agents/positions", json={"positions": {agent["id"]: position}})
    assert placed.status_code == 204 and not placed.content
    assert (await client.get(path)).json()["position"] == position

    removed = await client.delete(path)
    assert removed.status_code == 204 and not removed.content
    assert (await client.get(path)).status_code == 404
    assert (await client.delete(path)).status_code == 404
    assert (await client.get("/api/agents")).json() == [root]
    actions = await db.fetch(
        "SELECT action FROM activity_log WHERE tenant_id = $1 AND entity_id = $2 ORDER BY seq",
        tenant,
        str(agent_id),
    )
    assert [row["action"] for row in actions] == [
        "agent.created",
        "agent.updated",
        "agent.updated",
        "agent.updated",
        "agent.updated",
        "agent.updated",
        "agent.updated",
        "agent.deleted",
    ]


async def test_product_override_keeps_adapter_settings_and_can_follow_link_again(client, make_link):
    link = await make_link(kind="grok")
    agent = await _create(client, "Builder", link_id=str(link["id"]), adapter_config={"endpoint": "local"})
    path = f"/api/agents/{agent['id']}"
    assert agent["product"] == "grok_bot"
    updated = (await client.patch(path, json={"product": "grok_build"})).json()
    assert updated["adapter_config"] == {"endpoint": "local", "product": "grok_build"}
    assert updated["product"] == "grok_build"

    replaced = (await client.patch(path, json={"adapter_config": {"timeout_seconds": 30}})).json()
    assert replaced["adapter_config"] == {"timeout_seconds": 30, "product": "grok_build"}
    assert replaced["product"] == "grok_build"
    nested = (await client.patch(path, json={"adapter_config": {"endpoint": "local", "product": "codex"}})).json()
    assert nested["adapter_config"] == {"endpoint": "local", "product": "codex"}
    assert nested["product"] == "codex"
    branded = (await client.patch(path, json={"product": "antigravity"})).json()
    assert branded["product"] == "antigravity"
    assert branded["link_id"] == agent["link_id"]
    cleared = (await client.patch(path, json={"product": None})).json()
    assert cleared["product"] == "grok_bot"
    assert cleared["adapter_config"] == {"endpoint": "local"}
    other = await _create(client, "Coder", product="codex", link_id=str(link["id"]))
    assert (other["product"], other["link_kind"]) == ("codex", "grok")
    legacy = await _create(client, "Unknown", adapter_config={"product": "unsupported"})
    assert legacy["product"] == "custom"


async def test_clear_agent_positions(client, db, tenant, other_tenant, principal):
    foreign_owner = Principal(user_id=principal.user_id, tenant_id=other_tenant, email=principal.email)
    foreign = await service.create_agent(foreign_owner, AgentCreate(name="Foreign", adapter_type="mailbox"))
    position = {"x": 5, "y": -10}
    await service.save_positions(foreign_owner, {foreign.id: Position(**position)})

    one = await _create(client, "One")
    two = await _create(client, "Two")
    root_id = one["reports_to"]
    path = "/api/agents/positions"
    assert (await client.put(path, json={"positions": {}})).status_code == 204
    origin = {"x": -11.75, "y": 0}
    placed = await client.put(path, json={"positions": {one["id"]: position, root_id: origin}})
    assert placed.status_code == 204
    changed = await client.put(path, json={"positions": {one["id"]: None, two["id"]: position}})
    assert changed.status_code == 204
    assert (await client.get(f"/api/agents/{one['id']}")).json()["position"] is None
    # A decoded JSON null looks the same to a client but would trigger a second audit on clear.
    assert await db.fetchval(
        "SELECT position IS NULL FROM agents WHERE tenant_id = $1 AND id = $2", tenant, one["id"]
    )
    mixed = await client.put(path, json={"positions": {two["id"]: None, str(foreign.id): None}})
    assert mixed.status_code == 404
    assert (await client.get(f"/api/agents/{two['id']}")).json()["position"] == position
    assert (await client.get(f"/api/agents/{root_id}")).json()["position"] == origin
    updates = await db.fetch(
        "SELECT entity_id FROM activity_log WHERE tenant_id = $1 AND action = 'agent.updated' ORDER BY seq", tenant
    )
    assert [row["entity_id"] for row in updates] == [one["id"], root_id, one["id"], two["id"]]

    for _ in range(2):
        cleared = await client.delete(path)
        assert cleared.status_code == 204 and not cleared.content
    assert all(agent["position"] is None for agent in (await client.get("/api/agents")).json())
    assert (await service.get_agent(other_tenant, foreign.id))["position"] == position


@pytest.mark.parametrize(
    ("adapter_type", "initial", "ok", "expected"),
    [
        ("runs_http", "offline", True, "ready"),
        ("runs_http", "offline", False, "offline"),
        ("runs_http", "paused", True, "paused"),
        ("runs_http", "working", True, "working"),
        ("runs_http", "needs_you", True, "needs_you"),
        ("mailbox", "offline", True, "offline"),
    ],
)
async def test_connection_probe_updates_only_offline_runs_agent(client, tenant, adapter_type, initial, ok, expected):
    class ProbeAdapter:
        type = adapter_type
        capabilities = base.AdapterCapabilities(False, False, False, False, False, False)

        def config_schema(self):
            return []

        async def test(self, ctx):
            return base.AdapterTestResult(ok, "Fixture probe")

    with override_adapter(adapter_type, ProbeAdapter()):
        agent = await _create(client, "Worker", adapter_type=adapter_type)
        await service.set_agent_status(tenant, UUID(agent["id"]), initial)
        path = f"/api/agents/{agent['id']}"
        async with subscription(tenant, [TOPIC_TENANT]) as sub:
            response = await client.post(f"{path}/test")
            assert response.status_code == 200 and response.json()["ok"] is ok
            actual = (await client.get(path)).json()
            assert actual["status"] == expected
            if initial != expected:
                event = await sub.get(timeout=3)
                assert event.event == "agent" and event.payload == {"agent": actual}


async def test_org_cycle_protection_and_orphaned_roots(client):
    manager = await _create(client, "Manager")
    child = await _create(client, "Child", reports_to=manager["id"])
    associate = await _create(client, "Associate", reports_to=child["id"])
    root_id = manager["reports_to"]
    (root,) = (await client.get("/api/agents/org")).json()
    assert set(root) == AGENT_FIELDS | {"reports"}
    assert root["id"] == root_id
    assert root["reports"][0]["reports"][0]["reports"][0]["id"] == associate["id"]
    for source, parent in [
        (manager["id"], associate["id"]),
        (child["id"], child["id"]),
        (root_id, associate["id"]),
    ]:
        response = await client.patch(f"/api/agents/{source}", json={"reports_to": parent})
        assert response.status_code == 409 and response.json()["error"]["code"] == "reporting_cycle"
    orphan = await _create(client, "Standalone", reports_to=None)
    reparent = await client.patch(f"/api/agents/{root_id}", json={"reports_to": orphan["id"]})
    assert reparent.status_code == 409 and reparent.json()["error"]["code"] == "orchestrator_protected"
    protected = await client.delete(f"/api/agents/{root_id}")
    assert protected.status_code == 409 and protected.json()["error"]["code"] == "orchestrator_protected"
    assert (await client.delete(f"/api/agents/{manager['id']}")).status_code == 204
    org = (await client.get("/api/agents/org")).json()
    assert [node["id"] for node in org] == [root_id, child["id"], orphan["id"]]
    assert org[1]["reports_to"] is None
    assert org[1]["reports"][0]["id"] == associate["id"]
    assert (await client.patch(f"/api/agents/{associate['id']}", json={"reports_to": None})).json()[
        "reports_to"
    ] is None


async def test_concurrent_updates_cannot_introduce_cycle(client):
    one = await _create(client, "One")
    two = await _create(client, "Two")
    first, second = await asyncio.gather(
        client.patch(f"/api/agents/{one['id']}", json={"reports_to": two["id"]}),
        client.patch(f"/api/agents/{two['id']}", json={"reports_to": one["id"]}),
    )
    assert sorted((first.status_code, second.status_code)) == [200, 409]
    assert (first if first.status_code == 409 else second).json()["error"]["code"] == "reporting_cycle"


async def test_agent_isolation_and_invalid_inputs(client, db, tenant, other_tenant, principal, make_link):
    link = await make_link(tenant_id=other_tenant)
    foreign = await service.create_agent(
        Principal(user_id=principal.user_id, tenant_id=other_tenant, email=principal.email),
        AgentCreate(name="Foreign worker", adapter_type="mailbox", link_id=link["id"]),
    )
    own = await _create(client, "Own")
    path = f"/api/agents/{foreign.id}"
    for method, suffix, kwargs in [
        ("GET", "", {}),
        ("PATCH", "", {"json": {"name": "Altered"}}),
        ("DELETE", "", {}),
        ("POST", "/pause", {}),
        ("POST", "/resume", {}),
        ("POST", "/test", {}),
    ]:
        response = await client.request(method, path + suffix, **kwargs)
        assert response.status_code == 404, response.text
    assert await service.get_agent(tenant, foreign.id) is None
    assert not await service.agents_for_link(tenant, link["id"])
    assert foreign.id not in {card.id for card in await service.list_agent_cards(tenant)}
    assert str(foreign.id) not in (await client.get("/api/agents/org")).text
    mixed = {own["id"]: {"x": 1, "y": 2}, str(foreign.id): {"x": 3, "y": 4}}
    positions = await client.put("/api/agents/positions", json={"positions": mixed})
    assert positions.status_code == 404
    assert (await client.get(f"/api/agents/{own['id']}")).json()["position"] is None
    row = await service.get_agent(other_tenant, foreign.id)
    assert (row["name"], row["position"], row["status"]) == ("Foreign worker", None, "offline")

    for key, value in [("reports_to", str(foreign.id)), ("link_id", str(link["id"])), ("reports_to", str(uuid4()))]:
        created = await client.post("/api/agents", json={"name": "Invalid", "adapter_type": "mailbox", key: value})
        updated = await client.patch(f"/api/agents/{own['id']}", json={key: value})
        assert created.status_code == updated.status_code == 404
    for payload in [{"name": " "}, {"adapter_type": "unknown"}]:
        invalid = await client.post("/api/agents", json={"name": "Valid", "adapter_type": "mailbox", **payload})
        assert invalid.status_code == 422
    duplicate = await client.post("/api/agents", json={"name": "OWN", "adapter_type": "mailbox"})
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "agent_name_taken"
    invalid_positions = await client.put("/api/agents/positions", json={"positions": {own["id"]: {"x": 0}}})
    assert invalid_positions.status_code == 422


class FixtureAdapter:
    type = "openclaw_gateway"
    capabilities = base.AdapterCapabilities(True, True, False, False, False, True)

    def config_schema(self):
        return [
            base.ConfigField("address", "Address", type="url", required=True),
            base.ConfigField("api_key", "API key", secret=True, default="fixture-secret-default"),
            base.ConfigField("enabled", "Enabled", type="toggle", default=False),
            base.ConfigField("mode", "Mode", type="select", options=(base.ConfigOption("one", "One"),)),
        ]

    async def test(self, ctx):
        assert ctx.agent["link_id"] == ctx.link["id"]
        assert set(ctx.secrets) == {"api_key"}
        assert ctx.config == ctx.agent["adapter_config"] == {"address": "https://example.com"}
        return base.AdapterTestResult(
            True, "unused", (base.AdapterCheck("Ping", True, f"OK {ctx.secrets['api_key']}"),)
        )


async def test_adapter_registry_test_and_secret_lifecycle(client, db, tenant, make_link):
    original = "fixture-private-secret-value"
    rotated = "fixture-rotated-secret-value"
    link = await make_link()
    agent = await _create(
        client,
        "Harness",
        adapter_type="openclaw_gateway",
        link_id=str(link["id"]),
        adapter_config={"address": "https://example.com"},
        secrets={"api_key": original},
    )
    agent_id = UUID(agent["id"])
    path = f"/api/agents/{agent_id}"
    agent_secret = f"agent/{agent_id}/api_key"
    assert agent["where"] == "your_machine"
    assert agent["secret_names"] == ["api_key"]
    assert agent["adapter_config"] == {"address": "https://example.com"}
    assert await secrets.get_secret(tenant, agent_secret) == original
    raw = await db.fetchrow("SELECT ciphertext FROM secrets WHERE tenant_id = $1 AND name = $2", tenant, agent_secret)
    assert original not in raw["ciphertext"]
    for suffix in ("", "/org", f"/{agent_id}"):
        response = await client.get(f"/api/agents{suffix}")
        assert original not in response.text and raw["ciphertext"] not in response.text

    response = await client.get("/api/adapters")
    assert response.status_code == 200
    registry = response.json()
    assert [row["type"] for row in registry] == list(base.ADAPTER_TYPES)
    by_type = {row["type"]: row for row in registry}
    assert by_type["openclaw_gateway"] == {
        "type": "openclaw_gateway",
        "installed": False,
        "capabilities": None,
        "config_schema": [],
    }
    missing = await client.post(f"{path}/test")
    assert missing.status_code == 409 and missing.json()["error"]["code"] == "adapter_not_installed"
    with override_adapter("openclaw_gateway", FixtureAdapter()):
        response = await client.get("/api/adapters")
        assert "fixture-secret-default" not in response.text
        adapter = next(row for row in response.json() if row["type"] == "openclaw_gateway")
        assert adapter["installed"] and adapter["capabilities"] == FixtureAdapter.capabilities.to_dict()
        assert adapter["config_schema"] == [
            {"key": "address", "label": "Address", "type": "url", "required": True},
            {"key": "api_key", "label": "API key", "type": "secret", "required": False},
            {"key": "enabled", "label": "Enabled", "type": "boolean", "required": False, "default": False},
            {
                "key": "mode",
                "label": "Mode",
                "type": "select",
                "required": False,
                "options": [{"value": "one", "label": "One"}],
            },
        ]
        swapped = await client.patch(path, json={"secrets": {"api_key": rotated}})
        assert swapped.status_code == 200 and rotated not in swapped.text
        assert swapped.json()["adapter_capabilities"] == adapter["capabilities"]
        assert await secrets.get_secret(tenant, agent_secret) == rotated
        result = await client.post(f"{path}/test")
        assert result.json() == {"ok": True, "checks": [{"name": "Ping", "ok": True, "detail": "OK [redacted]"}]}
        rejected = await client.patch(path, json={"adapter_config": {"api_key": rotated}})
        assert rejected.status_code == 400 and rejected.json()["error"]["code"] == "secret_in_config"
        assert rotated not in rejected.text
        deleted = await client.patch(path, json={"secrets": {"api_key": None}})
        assert deleted.status_code == 200 and deleted.json()["secret_names"] == []
        assert await secrets.get_secret(tenant, agent_secret) is None
    assert (await client.patch(path, json={"secrets": {"api_key": original}})).status_code == 200
    assert (await client.delete(path)).status_code == 204
    assert await secrets.get_secret(tenant, agent_secret) is None
