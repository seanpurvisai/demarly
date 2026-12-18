"""Mailbox dispatch over loopback, with real tenant-scoped wake credentials."""

from datetime import UTC, datetime, timedelta

import pytest

from demarly.adapters.base import AdapterTestContext, DispatchContext
from demarly.adapters.mailbox import MailboxAdapter, wake_key_name
from demarly.secrets import put_secret
from tests.handoffs.support import closed_port_url, set_wake, wake_server


@pytest.mark.parametrize(("status", "wake", "delivered"), [(200, "delivered", True), (403, "rejected", False)])
async def test_dispatch_posts_one_metadata_only_wake(tenant, make_link, status, wake, delivered):
    events = []
    async with wake_server(status) as server:

        async def on_event(kind, data):
            assert not server.requests
            events.append((kind, data))

        link = await set_wake(await make_link(), server.url, key="local-test-key")
        ctx = DispatchContext(
            tenant, {"public_id": "ho_test", "brief": "private brief"}, {"name": "Worker"}, link, {}, on_event=on_event
        )
        result = await MailboxAdapter().dispatch(ctx)

    assert (result.outcome, result.delivered) == ("sent", delivered)
    assert result.output["wake"] == wake and result.output["http_status"] == status
    [request] = server.requests
    assert (request["method"], request["path"]) == ("POST", "/wake")
    assert request["headers"]["authorization"] == "Bearer local-test-key"
    assert request["json"] == {
        "schema": "demarly.wake.v1",
        "kind": "inbox_updated",
        "link": link["public_id"],
        "agent": "Worker",
        "handoff": "ho_test",
        "correlation": result.output["correlation"],
    }
    assert [data["state"] for kind, data in events if kind == "state"] == ["sent"]


async def test_dispatch_with_unreachable_or_unconfigured_wake(tenant, make_link):
    link = await make_link()
    adapter = MailboxAdapter()
    ctx = DispatchContext(tenant, {"public_id": "ho_test"}, {"name": "Worker"}, link, {})
    assert not adapter.capabilities_for(ctx.agent, link).can_wake
    result = await adapter.dispatch(ctx)
    assert (result.outcome, result.delivered, result.output["wake"]) == ("sent", None, "none")

    link["wake"] = {"url": closed_port_url()}
    result = await adapter.dispatch(ctx)
    assert adapter.capabilities_for(ctx.agent, link).can_wake
    assert (result.outcome, result.delivered, result.output["wake"]) == ("sent", None, "unknown")
    assert "http_status" not in result.output


async def test_connection_checks_link_and_recent_mcp_activity(tenant, make_link):
    adapter = MailboxAdapter()
    test = AdapterTestContext(tenant, {})
    missing = await adapter.test(test)
    assert not missing.ok and [c.name for c in missing.checks] == ["link"]

    test.link = await make_link()
    pending = await adapter.test(test)
    assert not pending.ok and {c.name: c.ok for c in pending.checks} == {"link": False, "seen": False, "wake": True}

    test.link.update(status="active", last_seen_at=datetime.now(UTC) - timedelta(hours=25))
    stale = await adapter.test(test)
    assert not stale.ok and not next(c.ok for c in stale.checks if c.name == "seen")

    test.link.update(last_seen_at=datetime.now(UTC), wake={"url": "http://127.0.0.1:8648/wake"})
    await put_secret(tenant, wake_key_name(test.link["id"]), "local-test-key")
    active = await adapter.test(test)
    assert active.ok and all(c.ok for c in active.checks) and active.details["wake_key"] is True
    assert "local-test-key" not in repr(active)
