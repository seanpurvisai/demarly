"""MCP tools: search, execute (read, blocked write, approval, policy allow), result, request,
scope and grant refusals, and isolation between links and tenants."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from demarly.errors import Conflict
from demarly.features.connectors import approvals, service
from demarly.features.connectors.tools import (
    ExecuteArgs,
    RequestArgs,
    ResultArgs,
    SearchArgs,
    _validate_required_arguments,
    connectors_execute,
    connectors_request,
    connectors_result,
    connectors_search,
)
from demarly.mcp import registry
from demarly.mcp.registry import McpToolError
from demarly.testing import make_mcp_context, override_service

SEND = {"to": "dana@northwind.example", "subject": "Hello", "body": "Sent by an agent."}


async def test_search_lists_only_callable_tools(connect, make_link, ctx_for, grant):
    await connect("mail")
    await connect("crm")
    link = await make_link()
    found = await connectors_search(ctx_for(link), SearchArgs(query="send an email"))
    assert found["connected"] == ["crm", "mail"]
    slugs = [t["slug"] for t in found["tools"]]
    assert "MAIL_SEARCH_MESSAGES" in slugs
    assert "MAIL_SEND_EMAIL" not in slugs  # default grant is read
    tool = found["tools"][0]
    assert set(tool) == {"slug", "toolkit", "description", "risk", "needs_approval", "arguments"}
    assert set(tool["arguments"]) == {"properties", "required"}

    await grant(link, "mail", "read_write")
    found = await connectors_search(ctx_for(link), SearchArgs(query="send an email", toolkit="mail"))
    send = next(t for t in found["tools"] if t["slug"] == "MAIL_SEND_EMAIL")
    assert send["risk"] == "write" and send["needs_approval"] is True
    assert send["arguments"]["required"] == ["to", "subject", "body"]
    assert all(t["toolkit"] == "mail" for t in found["tools"])

    reader = await make_link(scopes=["connectors:read"])
    await grant(reader, "mail", "read_write")
    found = await connectors_search(ctx_for(reader), SearchArgs(query="send email"))
    assert "MAIL_SEND_EMAIL" not in [t["slug"] for t in found["tools"]]  # no connectors:write

    with pytest.raises(McpToolError) as info:
        await connectors_search(ctx_for(link), SearchArgs(query="x", toolkit="tasks"))
    assert info.value.code == "not_connected"


async def test_read_executes_at_once_and_reflects_writes(connect, make_link, ctx_for, set_write_policy, grant, db):
    await connect("tasks")
    link = await make_link()
    ctx = ctx_for(link)
    listed = await connectors_execute(ctx, ExecuteArgs(tool="TASKS_LIST_TASKS", arguments={"status": "open"}))
    assert listed["status"] == "executed" and listed["truncated"] is False and listed["note"]
    assert len(listed["data"]["tasks"]) == 3

    await grant(link, "tasks", "read_write")
    link = await set_write_policy(link, "allow")
    created = await connectors_execute(ctx, ExecuteArgs(tool="tasks_create_task", arguments={"title": "Ship it"}))
    assert created["status"] == "executed" and created["data"]["task"]["id"] == "task_0005"
    again = await connectors_execute(ctx, ExecuteArgs(tool="TASKS_LIST_TASKS", arguments={"status": "open"}))
    assert "Ship it" in [t["title"] for t in again["data"]["tasks"]]

    rows = await db.fetch(
        "SELECT actor_type, actor_id, details FROM activity_log WHERE action = 'connector.execute' ORDER BY seq"
    )
    assert [r["details"]["tool"] for r in rows] == ["TASKS_LIST_TASKS", "TASKS_CREATE_TASK", "TASKS_LIST_TASKS"]
    assert all(r["actor_type"] == "link" and r["actor_id"] == link["id"] for r in rows)
    assert all("arguments" not in r["details"] and "Ship it" not in str(r["details"]) for r in rows)
    assert all(r["details"]["outcome"] == "ok" for r in rows)


async def test_write_blocked_by_default(connect, make_link, ctx_for, db, tenant):
    await connect("mail")
    link = await make_link()
    with pytest.raises(McpToolError) as info:
        await connectors_execute(ctx_for(link), ExecuteArgs(tool="MAIL_SEND_EMAIL", arguments=SEND))
    assert info.value.code == "forbidden" and info.value.data["reason"] == "write_not_granted"
    assert await db.fetchval("SELECT count(*) FROM approvals WHERE tenant_id = $1", tenant) == 0


async def test_refusals(connect, make_link, ctx_for, grant):
    await connect("mail")
    link = await make_link()
    await grant(link, "mail", "read_write")

    # Scope: the registry refuses without connectors:read; the handler refuses writes without connectors:write.
    with pytest.raises(McpToolError) as info:
        await registry.call_tool(ctx_for(link, scopes=["kb:read"]), "connectors_execute", {"tool": "MAIL_GET_MESSAGE"})
    assert info.value.code == "forbidden"
    with pytest.raises(McpToolError) as info:
        await connectors_execute(
            ctx_for(link, scopes=["connectors:read"]), ExecuteArgs(tool="MAIL_SEND_EMAIL", arguments=SEND)
        )
    assert info.value.data["reason"] == "missing_scope"

    # Grant none.
    await grant(link, "mail", "none")
    with pytest.raises(McpToolError) as info:
        await connectors_execute(ctx_for(link), ExecuteArgs(tool="MAIL_LIST_MESSAGES"))
    assert info.value.data["reason"] == "not_granted"

    # Tenant cap read-only beats a read_write grant.
    await grant(link, "mail", "read_write")
    conn = await service.get_connection_by_toolkit(link["tenant_id"], "mail")
    await service.set_tool_mode(link["tenant_id"], conn["id"], "read", None)
    with pytest.raises(McpToolError) as info:
        await connectors_execute(ctx_for(link), ExecuteArgs(tool="MAIL_SEND_EMAIL", arguments=SEND))
    assert info.value.data["reason"] == "disabled_by_workspace"

    # Unknown and unconnected tools.
    with pytest.raises(McpToolError) as info:
        await connectors_execute(ctx_for(link), ExecuteArgs(tool="SLACK_SEND"))
    assert info.value.code == "unknown_tool"
    with pytest.raises(McpToolError) as info:
        await connectors_execute(ctx_for(link), ExecuteArgs(tool="CRM_LIST_DEALS"))
    assert info.value.code == "not_connected"
    with pytest.raises(McpToolError) as info:
        await connectors_execute(ctx_for(link), ExecuteArgs(tool="MAIL_FLY_TO_MOON"))
    assert info.value.code == "unknown_tool"


async def test_write_with_approval_then_approve(
    connect, make_link, ctx_for, grant, principal, event_hub, tenant, next_event
):
    from demarly.events import subscription

    await connect("mail")
    link = await make_link(label="Claude at work")
    await grant(link, "mail", "read_write")
    ctx = ctx_for(link)
    async with subscription(tenant, ["tenant"]) as sub:
        pending = await connectors_execute(ctx, ExecuteArgs(tool="MAIL_SEND_EMAIL", arguments=SEND))
        created_event = await next_event(sub, "approval")
    assert pending["status"] == "pending_approval" and pending["request_id"].startswith("apr_")
    assert created_event.payload["approval"]["status"] == "pending"

    status = await connectors_result(ctx, ResultArgs(request_id=pending["request_id"]))
    assert status["status"] == "pending" and status["result"] is None

    [needs_you] = await approvals.list_pending(tenant)
    assert needs_you["public_id"] == pending["request_id"]
    assert needs_you["link_label"] == "Claude at work"
    assert needs_you["payload"]["arguments"] == SEND and needs_you["payload"]["tool"] == "MAIL_SEND_EMAIL"
    assert needs_you["summary"].startswith("Send email via Mail (built-in)")

    async with subscription(tenant, ["tenant"]) as sub:
        decided = await approvals.decide_approval(
            tenant, UUID(needs_you["id"]), approve=True, decided_by=principal.user_id
        )
        claimed_event = await next_event(sub, "approval")
        decided_event = await next_event(sub, "approval")
    assert claimed_event.payload["approval"]["status"] == "approved"
    assert decided["status"] == "executed" and decided["error"] is None
    assert decided["result"]["data"]["status"] == "sent" and decided["decided_at"]
    assert decided_event.payload["approval"]["status"] == "executed"

    outcome = await connectors_result(ctx, ResultArgs(request_id=pending["request_id"]))
    assert outcome["status"] == "executed" and outcome["result"]["data"]["message_id"] == "msg_0005"
    sent = await connectors_execute(ctx, ExecuteArgs(tool="MAIL_LIST_MESSAGES", arguments={"folder": "sent"}))
    assert "Hello" in [m["subject"] for m in sent["data"]["messages"]]
    assert await approvals.list_pending(tenant) == []


async def test_mail_lists_newest_writes_before_seed_messages(connect, make_link, ctx_for, grant, set_write_policy):
    await connect("mail")
    link = await make_link()
    await grant(link, "mail", "read_write")
    ctx = ctx_for(await set_write_policy(link, "allow"))

    async def execute(tool, **arguments):
        return (await connectors_execute(ctx, ExecuteArgs(tool=f"MAIL_{tool}", arguments=arguments)))["data"]

    for folder, tool, id_key in (("sent", "SEND_EMAIL", "message_id"), ("drafts", "CREATE_DRAFT", "draft_id")):
        seeded = await execute("LIST_MESSAGES", folder=folder)
        older = await execute(tool, **SEND)
        newer = await execute(tool, **(SEND | {"subject": "Latest"}))
        listed = await execute("LIST_MESSAGES", folder=folder)
        assert [message["id"] for message in listed["messages"]] == [
            newer[id_key],
            older[id_key],
            *(message["id"] for message in seeded["messages"]),
        ]
        limited = await execute("LIST_MESSAGES", folder=folder, limit=1)
        assert limited["messages"] == listed["messages"][:1]

    inbox = await execute("LIST_MESSAGES", limit=2)
    assert [message["id"] for message in inbox["messages"]] == ["msg_0001", "msg_0002"]


async def test_calendar_rejects_invalid_ranges_and_preserves_event(
    connect, make_link, ctx_for, grant, set_write_policy
):
    await connect("calendar")
    link = await make_link()
    await grant(link, "calendar", "read_write")
    ctx = ctx_for(await set_write_policy(link, "allow"))

    async def execute(tool, **arguments):
        return (await connectors_execute(ctx, ExecuteArgs(tool=f"CALENDAR_{tool}", arguments=arguments)))["data"]

    day = "2026-04-01"
    times = {"start": f"{day}T10:00", "end": f"{day}T12:00"}
    for bad_start in ("2026-02-29T10:00", f"{day}T24:00"):
        with pytest.raises(McpToolError, match="start must be a valid date and time"):
            await execute("CREATE_EVENT", title="Meeting", **(times | {"start": bad_start}))
    created = (await execute("CREATE_EVENT", title="Meeting", **times))["event"]
    event_id = created["id"]
    assert created["attendees"] == []

    for changes in ({"end": f"{day}T09:00"}, {"start": times["end"]}):
        with pytest.raises(McpToolError, match="end must be after start"):
            await execute("UPDATE_EVENT", event_id=event_id, title="Invalid update", **changes)
        assert (await execute("LIST_EVENTS", date=day))["events"] == [created]

    results = await asyncio.gather(
        execute("UPDATE_EVENT", event_id=event_id, start=f"{day}T11:30"),
        execute("UPDATE_EVENT", event_id=event_id, end=f"{day}T11:00"),
        return_exceptions=True,
    )
    [failed] = [result for result in results if isinstance(result, McpToolError)]
    [updated] = [result["event"] for result in results if isinstance(result, dict)]
    assert failed.code == "execution_failed"
    assert updated["start"] < updated["end"]
    assert (await execute("LIST_EVENTS", date=day))["events"] == [updated]


async def test_calendar_holds_the_event_lock_from_read_to_update(tenant, db, monkeypatch):
    from demarly.features.connectors import fake_provider as sample

    event = {"title": "Meeting", "start": "2026-04-01T10:00", "end": "2026-04-01T11:00"}
    created = (await sample.calendar_create_event(tenant, event))["event"]
    get = sample._get

    async def can_lock():
        async with db.get_pool().acquire() as other:
            return await other.fetchval(
                """SELECT true FROM connector_fake_records
                   WHERE tenant_id = $1 AND toolkit = 'calendar' AND collection = 'events' AND record_key = $2
                   FOR UPDATE SKIP LOCKED""",
                tenant,
                created["id"],
            )

    async def read_locked(*args, **kwargs):
        row = await get(*args, **kwargs)
        assert await can_lock() is None
        return row

    monkeypatch.setattr(sample, "_get", read_locked)
    assert await can_lock()
    await sample.calendar_update_event(tenant, {"event_id": created["id"], "title": "Updated"})
    assert await can_lock()


async def test_calendar_free_slots_validate_inputs_and_handle_overnight_events(
    connect, make_link, ctx_for, grant, set_write_policy
):
    await connect("calendar")
    link = await make_link()
    await grant(link, "calendar", "read_write")
    ctx = ctx_for(await set_write_policy(link, "allow"))

    async def execute(tool, **arguments):
        return (await connectors_execute(ctx, ExecuteArgs(tool=f"CALENDAR_{tool}", arguments=arguments)))["data"]

    day = "2026-04-02"
    with pytest.raises(McpToolError, match="duration_minutes must be between 1 and 480"):
        await execute("FIND_FREE_SLOTS", date=day, duration_minutes=0)
    for tool in ("LIST_EVENTS", "FIND_FREE_SLOTS"):
        with pytest.raises(McpToolError, match="date must be a valid day"):
            await execute(tool, date="2026-04-31")

    await execute("CREATE_EVENT", title="Overnight", start="2026-04-01T22:00", end=f"{day}T10:00")
    await execute("CREATE_EVENT", title="Overnight", start=f"{day}T11:00", end="2026-04-03T08:00")
    free = await execute("FIND_FREE_SLOTS", date=day)
    assert free["duration_minutes"] == 30
    assert free["slots"] == [
        {"start": f"{day}T10:00", "end": f"{day}T10:30"},
        {"start": f"{day}T10:30", "end": f"{day}T11:00"},
    ]


async def test_reject(connect, make_link, ctx_for, grant, principal, tenant, fake_provider):
    await connect("mail")
    link = await make_link()
    await grant(link, "mail", "read_write")
    pending = await connectors_execute(ctx_for(link), ExecuteArgs(tool="MAIL_SEND_EMAIL", arguments=SEND))
    [row] = await approvals.list_pending(tenant)
    rejected = await approvals.decide_approval(tenant, UUID(row["id"]), approve=False, decided_by=principal.user_id)
    assert rejected["status"] == "rejected" and rejected["result"] is None
    outcome = await connectors_result(ctx_for(link), ResultArgs(request_id=pending["request_id"]))
    assert outcome["status"] == "rejected"
    with pytest.raises(Conflict):
        await approvals.decide_approval(tenant, UUID(row["id"]), approve=True, decided_by=principal.user_id)


async def test_lost_write_confirmation_is_visible_but_not_replayed(
    connect, make_link, ctx_for, grant, principal, tenant, fake_provider, monkeypatch, client
):
    from demarly import db, jobs
    from demarly.features.handoffs import service as handoffs
    from demarly.features.handoffs.tools import (
        IdArgs,
        InboxArgs,
        ProgressArgs,
        handoff_inbox,
        handoff_progress,
        handoff_read,
    )
    from tests.handoffs.support import make_agent

    await connect("tasks")
    link = await make_link()
    await grant(link, "tasks", "read_write")
    ctx = ctx_for(link)
    agent = await make_agent(tenant, link=link)
    handoff = await handoffs.create_handoff(tenant, agent_id=agent["id"], title="Review", brief="Check once")
    await jobs.drain()
    await handoffs.advance(tenant, handoff["id"], "working")
    ref = handoff["public_id"]
    request = await connectors_execute(
        ctx, ExecuteArgs(tool="TASKS_CREATE_TASK", arguments={"title": "Check once"}, handoff=ref)
    )
    [row] = await approvals.list_pending(tenant)
    original = fake_provider.execute

    async def disconnected(*args, **kwargs):
        assert not db.in_transaction()
        await original(*args, **kwargs)
        raise asyncio.CancelledError

    execute = AsyncMock(side_effect=disconnected)
    monkeypatch.setattr(fake_provider, "execute", execute)
    with pytest.raises(asyncio.CancelledError):
        await approvals.decide_approval(tenant, UUID(row["id"]), approve=True, decided_by=principal.user_id)

    response = await client.get("/api/approvals?status=approved")
    assert [r["id"] for r in response.json()] == [row["id"]]
    result = await connectors_result(ctx, ResultArgs(request_id=request["request_id"]))
    assert result["status"] == "approved" and result["result"] is None
    assert "Do not repeat" in result["note"]
    assert [item["kind"] for item in (await handoff_inbox(ctx, InboxArgs()))["items"]] == ["follow_up"]
    detail = await handoff_read(ctx, IdArgs(id=ref))
    progress = await handoff_progress(ctx, ProgressArgs(id=ref, message="Checking the result"))
    for view in (detail, progress):
        [event] = view["approvals"]
        assert event["data"]["status"] == "approved" and event["data"]["note"] == result["note"]
    assert (await handoff_inbox(ctx, InboxArgs()))["items"] == []
    with pytest.raises(Conflict):
        await approvals.decide_approval(tenant, UUID(row["id"]), approve=True, decided_by=principal.user_id)
    execute.assert_awaited_once()


async def test_double_approve_executes_once(connect, make_link, ctx_for, grant, principal, tenant, fake_provider):
    await connect("mail")
    link = await make_link()
    await grant(link, "mail", "read_write")
    await connectors_execute(ctx_for(link), ExecuteArgs(tool="MAIL_SEND_EMAIL", arguments=SEND))
    [row] = await approvals.list_pending(tenant)

    calls = 0
    original = fake_provider.execute

    async def counting(*args, **kwargs):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return await original(*args, **kwargs)

    fake_provider.execute = counting
    results = await asyncio.gather(
        *(
            approvals.decide_approval(tenant, UUID(row["id"]), approve=True, decided_by=principal.user_id)
            for _ in range(3)
        ),
        return_exceptions=True,
    )
    assert calls == 1
    executed = [r for r in results if isinstance(r, dict)]
    conflicts = [r for r in results if isinstance(r, Conflict)]
    assert len(executed) == 1 and executed[0]["status"] == "executed"
    assert len(conflicts) == 2 and all(c.code == "already_decided" for c in conflicts)


async def test_write_allowed_by_policy_runs_at_once(connect, make_link, ctx_for, grant, set_write_policy, tenant):
    await connect("crm")
    link = await make_link()
    await grant(link, "crm", "read_write")
    link = await set_write_policy(link, "allow")
    moved = await connectors_execute(
        ctx_for(link), ExecuteArgs(tool="CRM_UPDATE_DEAL_STAGE", arguments={"deal_id": "deal_0002", "stage": "won"})
    )
    assert moved["status"] == "executed" and moved["data"]["deal"]["stage"] == "won"
    assert await approvals.list_pending(tenant) == []

    # Destructive tools always go through approval, even with policy allow.
    conn = await service.get_connection_by_toolkit(tenant, "crm")
    await service.set_tool_mode(tenant, conn["id"], "custom", ["CRM_DELETE_CONTACT", "CRM_LIST_CONTACTS"])
    await grant(link, "crm", "custom", ["CRM_DELETE_CONTACT"])
    pending = await connectors_execute(
        ctx_for(link), ExecuteArgs(tool="CRM_DELETE_CONTACT", arguments={"contact_id": "con_0001"})
    )
    assert pending["status"] == "pending_approval"


async def test_failed_execution_is_stored(connect, make_link, ctx_for, grant, principal, tenant):
    await connect("tasks")
    link = await make_link()
    await grant(link, "tasks", "read_write")
    pending = await connectors_execute(
        ctx_for(link), ExecuteArgs(tool="TASKS_COMPLETE_TASK", arguments={"task_id": "task_9999"})
    )
    [row] = await approvals.list_pending(tenant)
    decided = await approvals.decide_approval(tenant, UUID(row["id"]), approve=True, decided_by=principal.user_id)
    assert decided["status"] == "failed" and "task_9999" in decided["error"]
    outcome = await connectors_result(ctx_for(link), ResultArgs(request_id=pending["request_id"]))
    assert outcome["status"] == "failed" and outcome["error"]
    assert "Do not repeat" in outcome["note"]


async def test_execution_failure_on_read_raises(connect, make_link, ctx_for):
    await connect("mail")
    link = await make_link()
    with pytest.raises(McpToolError) as info:
        await connectors_execute(
            ctx_for(link), ExecuteArgs(tool="MAIL_GET_MESSAGE", arguments={"message_id": "msg_9999"})
        )
    assert info.value.code == "execution_failed"


@pytest.mark.parametrize(
    ("schema", "arguments"),
    [
        ({}, {}),
        ({"type": "object", "required": "title"}, {}),
        ({"type": "object", "oneOf": [{"required": ["title"]}, {"required": ["name"]}]}, {"name": "Task"}),
        (
            {"type": "object", "required": ["count", "enabled", "nullable"]},
            {"count": 0, "enabled": False, "nullable": None, "extra": ""},
        ),
    ],
)
def test_required_argument_check_preserves_flexible_schemas(schema, arguments):
    _validate_required_arguments(schema, arguments)


@pytest.mark.parametrize("extra", [{}, {"type": "object"}, {"type": ["object", "null"]}])
def test_required_argument_check_names_the_missing_field(extra):
    with pytest.raises(McpToolError) as info:
        _validate_required_arguments({**extra, "required": ["enabled", "title"]}, {"enabled": False})
    assert info.value.to_dict() == {
        "code": "invalid_arguments",
        "message": "Missing required connector arguments: title.",
    }


def test_missing_field_diagnostic_bounds_provider_text():
    with pytest.raises(McpToolError) as info:
        _validate_required_arguments({"required": ["bad\x00\ud800\nname", "x" * 300]}, {})
    assert info.value.message.startswith("Missing required connector arguments: bad name, ")
    assert len(info.value.message) < 210


async def test_missing_required_arguments_never_queue_or_execute(
    connect, make_link, ctx_for, grant, set_write_policy, fake_provider, monkeypatch, db, tenant, principal
):
    await connect("tasks")
    link = await make_link()
    await grant(link, "tasks", "read_write")
    execute = AsyncMock(wraps=fake_provider.execute)
    monkeypatch.setattr(fake_provider, "execute", execute)
    ctx = ctx_for(link)

    for policy in ("require_approval", "allow"):
        await set_write_policy(link, policy)
        with pytest.raises(McpToolError) as info:
            await registry.call_tool(ctx, "connectors_execute", {"tool": "TASKS_CREATE_TASK"})
        assert info.value.code == "invalid_arguments"
        assert "title" in info.value.message

    execute.assert_not_awaited()
    assert await db.fetchval("SELECT count(*) FROM approvals WHERE tenant_id = $1", tenant) == 0

    await set_write_policy(link, "require_approval")
    arguments = {"title": r"Review the launch checklist for \u0000 handling"}
    pending = await registry.call_tool(ctx, "connectors_execute", {"tool": "TASKS_CREATE_TASK", "arguments": arguments})
    assert pending["status"] == "pending_approval"
    [row] = await approvals.list_pending(tenant)
    assert row["payload"]["arguments"] == arguments
    execute.assert_not_awaited()

    decided = await approvals.decide_approval(tenant, UUID(row["id"]), approve=True, decided_by=principal.user_id)
    assert decided["status"] == "executed"
    assert decided["result"]["data"]["task"]["title"] == arguments["title"]
    execute.assert_awaited_once()


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("connectors_search", {"query": "marker\x00"}),
        ("connectors_search", {"toolkit": "marker\x00"}),
        ("connectors_execute", {"tool": "marker\x00"}),
        ("connectors_execute", {"tool": "TASKS_LIST_TASKS", "handoff": "marker\x00"}),
        ("connectors_result", {"request_id": "marker\x00"}),
        ("connectors_request", {"toolkit": "marker\x00", "reason": "Needed for a task"}),
        ("connectors_request", {"description": "marker\x00", "reason": "Needed for a task"}),
        ("connectors_request", {"toolkit": "tasks", "reason": "marker\x00"}),
    ],
)
async def test_invalid_connector_text_is_rejected_before_lookup(name, arguments):
    ctx = make_mcp_context(uuid4(), scopes=["connectors:read"])
    with pytest.raises(McpToolError) as info:
        await registry.call_tool(ctx, name, arguments)
    assert info.value.code == "invalid_arguments"
    assert "marker" not in str(info.value.to_dict())


async def test_nested_invalid_connector_text_never_queues_or_executes(
    connect, make_link, ctx_for, grant, fake_provider, monkeypatch, db, tenant
):
    await connect("tasks")
    link = await make_link()
    await grant(link, "tasks", "read_write")
    execute = AsyncMock(wraps=fake_provider.execute)
    monkeypatch.setattr(fake_provider, "execute", execute)

    for notes in ([{"label": "marker\x00"}], [{"marker\x00": "label"}], [{"label": "marker\ud800"}]):
        with pytest.raises(McpToolError) as info:
            await registry.call_tool(
                ctx_for(link),
                "connectors_execute",
                {"tool": "TASKS_CREATE_TASK", "arguments": {"title": "Task", "notes": notes}},
            )
        assert info.value.code == "invalid_arguments"
        assert "marker" not in str(info.value.to_dict())

    execute.assert_not_awaited()
    assert await db.fetchval("SELECT count(*) FROM approvals WHERE tenant_id = $1", tenant) == 0


async def test_large_results_are_truncated(connect, make_link, ctx_for, monkeypatch):
    await connect("mail")
    link = await make_link()
    monkeypatch.setattr(service, "MAX_RESULT_CHARS", 200)
    big = await connectors_execute(ctx_for(link), ExecuteArgs(tool="MAIL_LIST_MESSAGES"))
    assert big["truncated"] is True and big["data_text"].endswith("…[truncated]") and "data" not in big
    assert len(big["data_text"]) < 220 and big["original_chars"] > 200
    assert service.bound_result({"x": 1}) == {"data": {"x": 1}, "truncated": False}


async def test_handoff_outcome_is_posted(connect, make_link, ctx_for, grant, principal, tenant, db):
    await connect("mail")
    link = await make_link()
    await grant(link, "mail", "read_write")
    handoff_id = await db.fetchval(
        "INSERT INTO handoffs (tenant_id, public_id, link_id, title, state) VALUES ($1, 'ho_test1', $2, 'Email Dana',"
        " 'working') RETURNING id",
        tenant,
        link["id"],
    )
    pending = await connectors_execute(
        ctx_for(link), ExecuteArgs(tool="MAIL_SEND_EMAIL", arguments=SEND, handoff="ho_test1")
    )
    [row] = await approvals.list_pending(tenant)
    assert row["handoff_id"] == str(handoff_id)

    notes = []

    async def fake_note(tenant_id, handoff_id_, *, kind, data):
        notes.append((tenant_id, handoff_id_, kind, data))

    with override_service("demarly.features.handoffs.service.post_handoff_note", fake_note):
        await approvals.decide_approval(tenant, UUID(row["id"]), approve=True, decided_by=principal.user_id)
    [(_, _, _, warning), (t, h, kind, data)] = notes
    assert warning["status"] == "approved" and "Do not repeat" in warning["note"]
    assert (t, h, kind) == (tenant, handoff_id, "approval")
    assert data["status"] == "executed" and data["request_id"] == pending["request_id"]

    other = await make_link()
    with pytest.raises(McpToolError) as info:  # a handoff of another link
        await connectors_execute(ctx_for(other), ExecuteArgs(tool="MAIL_LIST_MESSAGES", handoff="ho_test1"))
    assert info.value.code == "unknown_handoff"


async def test_connector_request(make_link, ctx_for, tenant, connect):
    link = await make_link()
    ctx = ctx_for(link)
    created = await connectors_request(ctx, RequestArgs(toolkit="CRM", reason="To log the call with Dana."))
    assert created["status"] == "pending" and created["request_id"].startswith("apr_")
    dup = await connectors_request(ctx, RequestArgs(toolkit="crm", reason="Again"))
    assert dup == {"status": "pending", "request_id": created["request_id"], "duplicate": True}
    [row] = await approvals.list_pending(tenant)
    assert row["kind"] == "connector_request" and row["title"] == "Connect CRM (built-in)"
    assert row["payload"] == {"toolkit": "crm", "description": None, "reason": "To log the call with Dana."}

    with pytest.raises(McpToolError):
        await connectors_request(ctx, RequestArgs(reason="nothing named"))

    await connect("crm")
    decided = await approvals.get_approval(tenant, UUID(row["id"]))
    assert decided["status"] == "executed" and decided["result"]["connected"] is True
    status = await connectors_result(ctx, ResultArgs(request_id=created["request_id"]))
    assert status["status"] == "executed"


async def test_one_link_cannot_read_another_links_request(connect, make_link, ctx_for, grant, other_tenant):
    await connect("mail")
    mine = await make_link()
    other = await make_link()
    await grant(mine, "mail", "read_write")
    pending = await connectors_execute(ctx_for(mine), ExecuteArgs(tool="MAIL_SEND_EMAIL", arguments=SEND))
    with pytest.raises(McpToolError) as info:
        await connectors_result(ctx_for(other), ResultArgs(request_id=pending["request_id"]))
    assert info.value.code == "not_found"
    # Same link id but another tenant's context: unreachable too.
    foreign = make_mcp_context(other_tenant, link_id=mine["id"], scopes=["connectors:read"])
    with pytest.raises(McpToolError):
        await connectors_result(foreign, ResultArgs(request_id=pending["request_id"]))


async def test_other_tenants_connection_is_not_usable(connect, make_link, ctx_for, other_tenant, grant):
    await connect("mail", tenant_id=other_tenant)
    their_link = await make_link(tenant_id=other_tenant)
    await grant(their_link, "mail", "read_write")
    mine = await make_link()
    found = await connectors_search(ctx_for(mine), SearchArgs(query="mail"))
    assert found["tools"] == [] and found["connected"] == []
    with pytest.raises(McpToolError) as info:
        await connectors_execute(ctx_for(mine), ExecuteArgs(tool="MAIL_LIST_MESSAGES"))
    assert info.value.code == "not_connected"
