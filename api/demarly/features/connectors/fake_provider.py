"""Offline connector provider: four built-in apps (mail, calendar, tasks, a small CRM).

Used whenever `COMPOSIO_API_KEY` is unset, so the whole product works without a Composio account.
Each app has read tools, write tools and one destructive tool. State lives in
`connector_fake_records` per tenant and is seeded with the same fixtures on first use, so outputs are
deterministic and reads reflect earlier writes. Connecting is instant.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID

from demarly import db

from .provider import (
    ConnectionCheck,
    ConnectorProvider,
    ConnectStart,
    ExecutionResult,
    Risk,
    ToolInfo,
    ToolkitInfo,
)

Handler = Callable[[UUID, dict[str, Any]], Awaitable[Any]]


class ToolFailure(Exception):
    """A tool-level failure (bad input, record not found). Becomes an unsuccessful result."""


# --------------------------------------------------------------------------------------------
# Record store
# --------------------------------------------------------------------------------------------


async def _ensure_seeded(tenant_id: UUID, toolkit: str) -> None:
    exists = await db.fetchval(
        "SELECT 1 FROM connector_fake_records WHERE tenant_id = $1 AND toolkit = $2 AND collection = '_seeded'",
        tenant_id,
        toolkit,
    )
    if exists:
        return
    async with db.transaction():
        await db.advisory_xact_lock(f"connectors.fake:{tenant_id}:{toolkit}")
        exists = await db.fetchval(
            "SELECT 1 FROM connector_fake_records WHERE tenant_id = $1 AND toolkit = $2 AND collection = '_seeded'",
            tenant_id,
            toolkit,
        )
        if exists:
            return
        for collection, prefix, rows in _SEEDS.get(toolkit, []):
            for position, row in enumerate(rows, start=1):
                key = f"{prefix}_{position:04d}"
                await db.execute(
                    """
                    INSERT INTO connector_fake_records (tenant_id, toolkit, collection, record_key, position, data)
                    VALUES ($1, $2, $3, $4, $5, $6)
                    """,
                    tenant_id,
                    toolkit,
                    collection,
                    key,
                    position,
                    {"id": key, **row},
                )
        await db.execute(
            """
            INSERT INTO connector_fake_records (tenant_id, toolkit, collection, record_key, position, data)
            VALUES ($1, $2, '_seeded', 'seeded', 0, '{}'::jsonb)
            """,
            tenant_id,
            toolkit,
        )


async def _list(tenant_id: UUID, toolkit: str, collection: str) -> list[dict[str, Any]]:
    await _ensure_seeded(tenant_id, toolkit)
    rows = await db.fetch(
        """
        SELECT data FROM connector_fake_records
        WHERE tenant_id = $1 AND toolkit = $2 AND collection = $3
        ORDER BY position, record_key
        """,
        tenant_id,
        toolkit,
        collection,
    )
    return [r["data"] for r in rows]


async def _get(tenant_id: UUID, toolkit: str, collection: str, key: str, *, for_update: bool = False) -> dict[str, Any]:
    await _ensure_seeded(tenant_id, toolkit)
    sql = """
        SELECT data FROM connector_fake_records
        WHERE tenant_id = $1 AND toolkit = $2 AND collection = $3 AND record_key = $4
        """
    if for_update:
        sql += " FOR UPDATE"
    data = await db.fetchval(sql, tenant_id, toolkit, collection, str(key))
    if data is None:
        raise ToolFailure(f"No {collection[:-1]} with id {key!r}.")
    return data


async def _insert(tenant_id: UUID, toolkit: str, collection: str, prefix: str, row: dict[str, Any]) -> dict[str, Any]:
    await _ensure_seeded(tenant_id, toolkit)
    async with db.transaction():
        await db.advisory_xact_lock(f"connectors.fake:{tenant_id}:{toolkit}:{collection}")
        position = await db.fetchval(
            """
            SELECT coalesce(max(position), 0) + 1 FROM connector_fake_records
            WHERE tenant_id = $1 AND toolkit = $2 AND collection = $3
            """,
            tenant_id,
            toolkit,
            collection,
        )
        key = f"{prefix}_{position:04d}"
        data = {"id": key, **row}
        await db.execute(
            """
            INSERT INTO connector_fake_records (tenant_id, toolkit, collection, record_key, position, data)
            VALUES ($1, $2, $3, $4, $5, $6)
            """,
            tenant_id,
            toolkit,
            collection,
            key,
            position,
            data,
        )
    return data


async def _update(
    tenant_id: UUID,
    toolkit: str,
    collection: str,
    key: str,
    changes: dict[str, Any],
    *,
    validate: Callable[[dict[str, Any]], object] | None = None,
) -> dict[str, Any]:
    async with db.transaction():
        current = await _get(tenant_id, toolkit, collection, key, for_update=True)
        data = {**current, **{k: v for k, v in changes.items() if v is not None}, "id": current["id"]}
        if validate is not None:
            validate(data)
        await db.execute(
            """
            UPDATE connector_fake_records SET data = $5, updated_at = now()
            WHERE tenant_id = $1 AND toolkit = $2 AND collection = $3 AND record_key = $4
            """,
            tenant_id,
            toolkit,
            collection,
            str(key),
            data,
        )
    return data


async def _delete(tenant_id: UUID, toolkit: str, collection: str, key: str) -> None:
    await _ensure_seeded(tenant_id, toolkit)
    n = await db.execute_count(
        """
        DELETE FROM connector_fake_records
        WHERE tenant_id = $1 AND toolkit = $2 AND collection = $3 AND record_key = $4
        """,
        tenant_id,
        toolkit,
        collection,
        str(key),
    )
    if not n:
        raise ToolFailure(f"No {collection[:-1]} with id {key!r}.")


def _limit(args: dict[str, Any], default: int = 20) -> int:
    return max(1, min(int(args.get("limit") or default), 100))


def _matches(record: dict[str, Any], query: str, fields: tuple[str, ...]) -> bool:
    words = [w for w in re.split(r"\W+", query.lower()) if w]
    haystack = " ".join(str(record.get(f, "")) for f in fields).lower()
    return all(w in haystack for w in words)


# --------------------------------------------------------------------------------------------
# Mail
# --------------------------------------------------------------------------------------------


def _mail_summary(m: dict[str, Any]) -> dict[str, Any]:
    return {k: m.get(k) for k in ("id", "folder", "from", "to", "subject", "date")} | {
        "snippet": str(m.get("body", ""))[:80]
    }


async def mail_list_messages(tenant_id: UUID, args: dict[str, Any]) -> Any:
    folder = args.get("folder") or "inbox"
    rows = [m for m in await _list(tenant_id, "mail", "messages") if m.get("folder") == folder]
    if folder in ("sent", "drafts"):
        rows.reverse()  # New messages are stored after the preordered seed messages.
    return {"folder": folder, "messages": [_mail_summary(m) for m in rows[: _limit(args)]]}


async def mail_get_message(tenant_id: UUID, args: dict[str, Any]) -> Any:
    return {"message": await _get(tenant_id, "mail", "messages", args["message_id"])}


async def mail_search_messages(tenant_id: UUID, args: dict[str, Any]) -> Any:
    rows = await _list(tenant_id, "mail", "messages")
    hits = [m for m in rows if _matches(m, args["query"], ("from", "to", "subject", "body"))]
    return {"messages": [_mail_summary(m) for m in hits[: _limit(args)]]}


async def mail_send_email(tenant_id: UUID, args: dict[str, Any]) -> Any:
    row = await _insert(
        tenant_id,
        "mail",
        "messages",
        "msg",
        {
            "folder": "sent",
            "from": "me@example.test",
            "to": args["to"],
            "cc": args.get("cc"),
            "subject": args["subject"],
            "body": args["body"],
            "date": None,
        },
    )
    return {"message_id": row["id"], "status": "sent"}


async def mail_create_draft(tenant_id: UUID, args: dict[str, Any]) -> Any:
    row = await _insert(
        tenant_id,
        "mail",
        "messages",
        "msg",
        {
            "folder": "drafts",
            "from": "me@example.test",
            "to": args["to"],
            "subject": args["subject"],
            "body": args["body"],
            "date": None,
        },
    )
    return {"draft_id": row["id"], "status": "draft"}


async def mail_delete_message(tenant_id: UUID, args: dict[str, Any]) -> Any:
    await _delete(tenant_id, "mail", "messages", args["message_id"])
    return {"message_id": args["message_id"], "deleted": True}


# --------------------------------------------------------------------------------------------
# Calendar
# --------------------------------------------------------------------------------------------

_DATE = r"\d{4}-\d{2}-\d{2}"
_TIME = rf"{_DATE}T\d{{2}}:\d{{2}}"


def _check_date(value: str) -> date:
    try:
        if re.fullmatch(_DATE, value):
            return date.fromisoformat(value)
    except ValueError:
        pass
    raise ToolFailure("date must be a valid day in YYYY-MM-DD format.")


def _check_time(value: str, name: str) -> datetime:
    try:
        if re.fullmatch(_TIME, value):
            return datetime.fromisoformat(value)
    except ValueError:
        pass
    raise ToolFailure(f"{name} must be a valid date and time in YYYY-MM-DDTHH:MM format.")


def _event_times(event: dict[str, Any]) -> tuple[datetime, datetime]:
    start, end = _check_time(event["start"], "start"), _check_time(event["end"], "end")
    if end <= start:
        raise ToolFailure("end must be after start.")
    return start, end


async def calendar_list_events(tenant_id: UUID, args: dict[str, Any]) -> Any:
    day = args.get("date")
    if day is not None:
        _check_date(day)
    rows = await _list(tenant_id, "calendar", "events")
    if day is not None:
        rows = [e for e in rows if str(e.get("start", "")).startswith(day)]
    rows.sort(key=lambda e: (e.get("start", ""), e["id"]))
    return {"events": rows[: _limit(args)]}


async def calendar_find_free_slots(tenant_id: UUID, args: dict[str, Any]) -> Any:
    day = _check_date(args["date"])
    duration = args.get("duration_minutes")
    if duration is None:
        duration = 30
    if not 1 <= duration <= 480:
        raise ToolFailure("duration_minutes must be between 1 and 480.")
    busy = []
    for event in await _list(tenant_id, "calendar", "events"):
        try:
            busy.append(_event_times(event))
        except ToolFailure:
            # Earlier versions could persist invalid timestamps or inverted ranges.
            continue
    slots = []
    start = datetime.combine(day, time(9))
    close = datetime.combine(day, time(17))
    length = timedelta(minutes=duration)
    step = timedelta(minutes=30)
    while (end := start + length) <= close:
        if all(end <= busy_start or start >= busy_end for busy_start, busy_end in busy):
            slots.append(
                {
                    "start": start.isoformat(timespec="minutes"),
                    "end": end.isoformat(timespec="minutes"),
                }
            )
        start += step
    return {"date": args["date"], "duration_minutes": duration, "slots": slots}


async def calendar_create_event(tenant_id: UUID, args: dict[str, Any]) -> Any:
    event = {
        "title": args["title"],
        "start": args["start"],
        "end": args["end"],
        "attendees": args.get("attendees") or [],
    }
    _event_times(event)
    return {"event": await _insert(tenant_id, "calendar", "events", "evt", event)}


async def calendar_update_event(tenant_id: UUID, args: dict[str, Any]) -> Any:
    changes = {k: args.get(k) for k in ("title", "start", "end")}
    event = await _update(tenant_id, "calendar", "events", args["event_id"], changes, validate=_event_times)
    return {"event": event}


async def calendar_delete_event(tenant_id: UUID, args: dict[str, Any]) -> Any:
    await _delete(tenant_id, "calendar", "events", args["event_id"])
    return {"event_id": args["event_id"], "deleted": True}


# --------------------------------------------------------------------------------------------
# Tasks
# --------------------------------------------------------------------------------------------


async def tasks_list_tasks(tenant_id: UUID, args: dict[str, Any]) -> Any:
    rows = await _list(tenant_id, "tasks", "tasks")
    if args.get("status"):
        rows = [t for t in rows if t.get("status") == args["status"]]
    return {"tasks": rows[: _limit(args)]}


async def tasks_get_task(tenant_id: UUID, args: dict[str, Any]) -> Any:
    return {"task": await _get(tenant_id, "tasks", "tasks", args["task_id"])}


async def tasks_create_task(tenant_id: UUID, args: dict[str, Any]) -> Any:
    row = await _insert(
        tenant_id,
        "tasks",
        "tasks",
        "task",
        {"title": args["title"], "notes": args.get("notes") or "", "due": args.get("due"), "status": "open"},
    )
    return {"task": row}


async def tasks_complete_task(tenant_id: UUID, args: dict[str, Any]) -> Any:
    return {"task": await _update(tenant_id, "tasks", "tasks", args["task_id"], {"status": "done"})}


async def tasks_delete_task(tenant_id: UUID, args: dict[str, Any]) -> Any:
    await _delete(tenant_id, "tasks", "tasks", args["task_id"])
    return {"task_id": args["task_id"], "deleted": True}


# --------------------------------------------------------------------------------------------
# CRM
# --------------------------------------------------------------------------------------------

_DEAL_STAGES = ("lead", "qualified", "proposal", "won", "lost")


async def crm_list_contacts(tenant_id: UUID, args: dict[str, Any]) -> Any:
    return {"contacts": (await _list(tenant_id, "crm", "contacts"))[: _limit(args)]}


async def crm_search_contacts(tenant_id: UUID, args: dict[str, Any]) -> Any:
    rows = await _list(tenant_id, "crm", "contacts")
    return {"contacts": [c for c in rows if _matches(c, args["query"], ("name", "email", "company"))][: _limit(args)]}


async def crm_list_deals(tenant_id: UUID, args: dict[str, Any]) -> Any:
    rows = await _list(tenant_id, "crm", "deals")
    if args.get("stage"):
        rows = [d for d in rows if d.get("stage") == args["stage"]]
    return {"deals": rows[: _limit(args)]}


async def crm_create_contact(tenant_id: UUID, args: dict[str, Any]) -> Any:
    row = await _insert(
        tenant_id,
        "crm",
        "contacts",
        "con",
        {"name": args["name"], "email": args["email"], "company": args.get("company") or ""},
    )
    return {"contact": row}


async def crm_update_deal_stage(tenant_id: UUID, args: dict[str, Any]) -> Any:
    if args["stage"] not in _DEAL_STAGES:
        raise ToolFailure(f"stage must be one of: {', '.join(_DEAL_STAGES)}.")
    return {"deal": await _update(tenant_id, "crm", "deals", args["deal_id"], {"stage": args["stage"]})}


async def crm_delete_contact(tenant_id: UUID, args: dict[str, Any]) -> Any:
    await _delete(tenant_id, "crm", "contacts", args["contact_id"])
    return {"contact_id": args["contact_id"], "deleted": True}


# --------------------------------------------------------------------------------------------
# Catalogue
# --------------------------------------------------------------------------------------------


def _schema(required: dict[str, tuple[str, str]], optional: dict[str, tuple[str, str]] | None = None) -> dict:
    props: dict[str, Any] = {}
    for name, (type_, desc) in {**required, **(optional or {})}.items():
        prop: dict[str, Any] = {"type": type_, "description": desc}
        if type_ == "array":
            prop["items"] = {"type": "string"}
        props[name] = prop
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


@dataclass(frozen=True)
class FakeTool:
    info: ToolInfo
    handler: Handler


def _tool(
    toolkit: str, suffix: str, name: str, risk: Risk, description: str, schema: dict, handler: Handler
) -> FakeTool:
    return FakeTool(
        ToolInfo(
            slug=f"{toolkit.upper()}_{suffix}",
            toolkit=toolkit,
            name=name,
            description=description,
            risk=risk,
            input_schema=schema,
        ),
        handler,
    )


_LIMIT = {"limit": ("integer", "Most results to return (default 20).")}

FAKE_TOOLKITS: tuple[ToolkitInfo, ...] = (
    ToolkitInfo("mail", "Mail (built-in)", "Made-up messages: read, search, draft and send.", "Email and calendar"),
    ToolkitInfo("calendar", "Calendar (built-in)", "Made-up events and free time.", "Email and calendar"),
    ToolkitInfo("tasks", "Tasks (built-in)", "A to-do list with projects of one.", "Project management"),
    ToolkitInfo("crm", "CRM (built-in)", "Made-up contacts and deals.", "CRM and sales"),
)

FAKE_TOOLS: tuple[FakeTool, ...] = (
    _tool(
        "mail",
        "LIST_MESSAGES",
        "List messages",
        "read",
        "List email messages in a folder (inbox, sent or drafts), newest first.",
        _schema({}, {"folder": ("string", "inbox, sent or drafts (default inbox)."), **_LIMIT}),
        mail_list_messages,
    ),
    _tool(
        "mail",
        "GET_MESSAGE",
        "Get message",
        "read",
        "Read one email message in full by its id.",
        _schema({"message_id": ("string", "Message id, e.g. msg_0001.")}),
        mail_get_message,
    ),
    _tool(
        "mail",
        "SEARCH_MESSAGES",
        "Search messages",
        "read",
        "Search email by sender, recipient, subject or body text.",
        _schema({"query": ("string", "Words to find.")}, _LIMIT),
        mail_search_messages,
    ),
    _tool(
        "mail",
        "SEND_EMAIL",
        "Send email",
        "write",
        "Send an email message to one recipient.",
        _schema(
            {
                "to": ("string", "Recipient address."),
                "subject": ("string", "Subject line."),
                "body": ("string", "Plain-text body."),
            },
            {"cc": ("string", "Optional cc address.")},
        ),
        mail_send_email,
    ),
    _tool(
        "mail",
        "CREATE_DRAFT",
        "Create draft",
        "write",
        "Save an email draft without sending it.",
        _schema(
            {
                "to": ("string", "Recipient address."),
                "subject": ("string", "Subject line."),
                "body": ("string", "Plain-text body."),
            }
        ),
        mail_create_draft,
    ),
    _tool(
        "mail",
        "DELETE_MESSAGE",
        "Delete message",
        "destructive",
        "Permanently delete an email message.",
        _schema({"message_id": ("string", "Message id.")}),
        mail_delete_message,
    ),
    _tool(
        "calendar",
        "LIST_EVENTS",
        "List events",
        "read",
        "List calendar events, optionally for one day.",
        _schema({}, {"date": ("string", "Day as YYYY-MM-DD."), **_LIMIT}),
        calendar_list_events,
    ),
    _tool(
        "calendar",
        "FIND_FREE_SLOTS",
        "Find free time",
        "read",
        "Find free meeting slots between 09:00 and 17:00 on a day.",
        _schema(
            {"date": ("string", "Day as YYYY-MM-DD.")},
            {"duration_minutes": ("integer", "Meeting length (default 30).")},
        ),
        calendar_find_free_slots,
    ),
    _tool(
        "calendar",
        "CREATE_EVENT",
        "Create event",
        "write",
        "Create a calendar event or meeting.",
        _schema(
            {
                "title": ("string", "Event title."),
                "start": ("string", "Start, YYYY-MM-DDTHH:MM."),
                "end": ("string", "End, YYYY-MM-DDTHH:MM."),
            },
            {"attendees": ("array", "Attendee email addresses.")},
        ),
        calendar_create_event,
    ),
    _tool(
        "calendar",
        "UPDATE_EVENT",
        "Update event",
        "write",
        "Change the title or time of a calendar event.",
        _schema(
            {"event_id": ("string", "Event id.")},
            {"title": ("string", "New title."), "start": ("string", "New start."), "end": ("string", "New end.")},
        ),
        calendar_update_event,
    ),
    _tool(
        "calendar",
        "DELETE_EVENT",
        "Delete event",
        "destructive",
        "Cancel and delete a calendar event.",
        _schema({"event_id": ("string", "Event id.")}),
        calendar_delete_event,
    ),
    _tool(
        "tasks",
        "LIST_TASKS",
        "List tasks",
        "read",
        "List to-do tasks, optionally only open or done ones.",
        _schema({}, {"status": ("string", "open or done."), **_LIMIT}),
        tasks_list_tasks,
    ),
    _tool(
        "tasks",
        "GET_TASK",
        "Get task",
        "read",
        "Read one task by its id.",
        _schema({"task_id": ("string", "Task id.")}),
        tasks_get_task,
    ),
    _tool(
        "tasks",
        "CREATE_TASK",
        "Create task",
        "write",
        "Add a to-do task.",
        _schema(
            {"title": ("string", "Task title.")},
            {"notes": ("string", "Details."), "due": ("string", "Due date, YYYY-MM-DD.")},
        ),
        tasks_create_task,
    ),
    _tool(
        "tasks",
        "COMPLETE_TASK",
        "Complete task",
        "write",
        "Mark a task as done.",
        _schema({"task_id": ("string", "Task id.")}),
        tasks_complete_task,
    ),
    _tool(
        "tasks",
        "DELETE_TASK",
        "Delete task",
        "destructive",
        "Permanently delete a task.",
        _schema({"task_id": ("string", "Task id.")}),
        tasks_delete_task,
    ),
    _tool(
        "crm",
        "LIST_CONTACTS",
        "List contacts",
        "read",
        "List customer contacts in the CRM.",
        _schema({}, _LIMIT),
        crm_list_contacts,
    ),
    _tool(
        "crm",
        "SEARCH_CONTACTS",
        "Search contacts",
        "read",
        "Find customer contacts by name, email or company.",
        _schema({"query": ("string", "Words to find.")}, _LIMIT),
        crm_search_contacts,
    ),
    _tool(
        "crm",
        "LIST_DEALS",
        "List deals",
        "read",
        "List sales deals in the pipeline, optionally by stage.",
        _schema({}, {"stage": ("string", "lead, qualified, proposal, won or lost."), **_LIMIT}),
        crm_list_deals,
    ),
    _tool(
        "crm",
        "CREATE_CONTACT",
        "Create contact",
        "write",
        "Add a customer contact to the CRM.",
        _schema(
            {"name": ("string", "Full name."), "email": ("string", "Email address.")},
            {"company": ("string", "Company name.")},
        ),
        crm_create_contact,
    ),
    _tool(
        "crm",
        "UPDATE_DEAL_STAGE",
        "Move deal",
        "write",
        "Move a sales deal to another pipeline stage.",
        _schema({"deal_id": ("string", "Deal id."), "stage": ("string", "lead, qualified, proposal, won or lost.")}),
        crm_update_deal_stage,
    ),
    _tool(
        "crm",
        "DELETE_CONTACT",
        "Delete contact",
        "destructive",
        "Permanently delete a CRM contact.",
        _schema({"contact_id": ("string", "Contact id.")}),
        crm_delete_contact,
    ),
)

_TOOLS_BY_SLUG = {t.info.slug: t for t in FAKE_TOOLS}

_SEEDS: dict[str, list[tuple[str, str, list[dict[str, Any]]]]] = {
    "mail": [
        (
            "messages",
            "msg",
            [
                {
                    "folder": "inbox",
                    "from": "dana@northwind.example",
                    "to": "me@example.test",
                    "subject": "Q3 pricing proposal",
                    "date": "2026-03-02T09:14",
                    "body": "Hi, attached is the revised pricing for Q3. Can we review it on Thursday?",
                },
                {
                    "folder": "inbox",
                    "from": "billing@cloudhost.example",
                    "to": "me@example.test",
                    "subject": "Your invoice for February",
                    "date": "2026-03-01T07:00",
                    "body": "Invoice INV-2207 for 412.00 EUR is due on 15 March.",
                },
                {
                    "folder": "inbox",
                    "from": "sam@contoso.example",
                    "to": "me@example.test",
                    "subject": "Intro: Contoso x your team",
                    "date": "2026-02-27T16:40",
                    "body": "Great to meet last week. Shall we set up a call to talk about the pilot?",
                },
                {
                    "folder": "sent",
                    "from": "me@example.test",
                    "to": "dana@northwind.example",
                    "subject": "Re: Q3 pricing proposal",
                    "date": "2026-02-26T11:05",
                    "body": "Thanks Dana, I'll take a look and come back to you.",
                },
            ],
        ),
    ],
    "calendar": [
        (
            "events",
            "evt",
            [
                {
                    "title": "Weekly team sync",
                    "start": "2026-03-02T10:00",
                    "end": "2026-03-02T10:30",
                    "attendees": ["team@example.test"],
                },
                {
                    "title": "Pricing review with Northwind",
                    "start": "2026-03-05T14:00",
                    "end": "2026-03-05T15:00",
                    "attendees": ["dana@northwind.example"],
                },
                {"title": "Lunch", "start": "2026-03-02T12:30", "end": "2026-03-02T13:30", "attendees": []},
            ],
        ),
    ],
    "tasks": [
        (
            "tasks",
            "task",
            [
                {"title": "Send revised proposal to Northwind", "notes": "", "due": "2026-03-04", "status": "open"},
                {"title": "Pay cloud hosting invoice", "notes": "INV-2207", "due": "2026-03-15", "status": "open"},
                {"title": "Book pilot call with Contoso", "notes": "", "due": None, "status": "open"},
                {"title": "Update onboarding doc", "notes": "", "due": None, "status": "done"},
            ],
        ),
    ],
    "crm": [
        (
            "contacts",
            "con",
            [
                {"name": "Dana Whitfield", "email": "dana@northwind.example", "company": "Northwind"},
                {"name": "Sam Okafor", "email": "sam@contoso.example", "company": "Contoso"},
                {"name": "Priya Raman", "email": "priya@fabrikam.example", "company": "Fabrikam"},
            ],
        ),
        (
            "deals",
            "deal",
            [
                {"name": "Northwind annual plan", "company": "Northwind", "amount": 24000, "stage": "proposal"},
                {"name": "Contoso pilot", "company": "Contoso", "amount": 6000, "stage": "qualified"},
                {"name": "Fabrikam expansion", "company": "Fabrikam", "amount": 15000, "stage": "lead"},
            ],
        ),
    ],
}

# A few words agents use that the demo tool texts do not.
_SYNONYMS = {
    "email": "mail",
    "emails": "mail",
    "inbox": "mail",
    "message": "mail",
    "meeting": "event",
    "meetings": "event",
    "schedule": "calendar",
    "availability": "free",
    "todo": "task",
    "todos": "task",
    "reminder": "task",
    "customer": "contact",
    "customers": "contact",
    "lead": "deal",
    "pipeline": "deal",
    "sales": "deal",
}


def _words(text: str) -> set[str]:
    words = {w for w in re.split(r"[^a-z0-9]+", text.lower()) if len(w) > 1}
    return words | {_SYNONYMS[w] for w in words if w in _SYNONYMS} | {w[:-1] for w in words if w.endswith("s")}


def _score(tool: ToolInfo, query_words: set[str]) -> int:
    text = _words(f"{tool.slug.replace('_', ' ')} {tool.name} {tool.description} {tool.toolkit}")
    return len(query_words & text)


def validate_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> None:
    """A small JSON-schema subset check: required keys, no unknown keys, basic types."""
    props: dict[str, Any] = schema.get("properties", {})
    missing = [k for k in schema.get("required", []) if arguments.get(k) in (None, "")]
    if missing:
        raise ToolFailure(f"Missing argument: {', '.join(missing)}.")
    unknown = [k for k in arguments if k not in props]
    if unknown and schema.get("additionalProperties") is False:
        raise ToolFailure(f"Unknown argument: {', '.join(sorted(unknown))}.")
    for key, value in arguments.items():
        expected = props.get(key, {}).get("type")
        if value is None or expected is None:
            continue
        ok = {
            "string": isinstance(value, str),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "array": isinstance(value, list),
        }.get(expected, True)
        if not ok:
            raise ToolFailure(f"Argument {key} must be a {expected}.")


class FakeProvider(ConnectorProvider):
    name = "fake"

    @property
    def configured(self) -> bool:
        return False

    @property
    def note(self) -> str | None:
        return (
            "Composio is not configured, so built-in apps with made-up data are shown. "
            "Set COMPOSIO_API_KEY to use real apps."
        )

    async def list_toolkits(self, query: str | None = None) -> list[ToolkitInfo]:
        items = list(FAKE_TOOLKITS)
        if query and query.strip():
            q = query.strip().lower()
            items = [t for t in items if q in t.key or q in t.name.lower() or q in t.description.lower()]
        return [ToolkitInfo(t.key, t.name, t.description, t.category, None, "none") for t in items]

    async def start_connection(self, tenant_id: UUID, toolkit: str, *, callback_url: str) -> ConnectStart:
        if toolkit not in {t.key for t in FAKE_TOOLKITS}:
            raise ValueError(f"unknown toolkit {toolkit!r}")
        await _ensure_seeded(tenant_id, toolkit)
        return ConnectStart(
            provider_connection_id=f"fake_{toolkit}",
            status="active",
            redirect_url=None,
            account_label="me@example.test",
        )

    async def check_connection(self, tenant_id: UUID, provider_connection_id: str) -> ConnectionCheck:
        return ConnectionCheck(status="active", account_label="me@example.test")

    async def delete_connection(self, tenant_id: UUID, provider_connection_id: str) -> None:
        return None

    async def list_tools(self, toolkit: str) -> list[ToolInfo]:
        return [t.info for t in FAKE_TOOLS if t.info.toolkit == toolkit]

    async def search_tools(self, query: str, toolkits: list[str], *, limit: int = 10) -> list[ToolInfo]:
        wanted = set(toolkits)
        candidates = [t.info for t in FAKE_TOOLS if t.info.toolkit in wanted]
        words = _words(query or "")
        if not words:
            return candidates[:limit]
        scored = [(s, t) for t in candidates if (s := _score(t, words)) > 0]
        scored.sort(key=lambda pair: (-pair[0], pair[1].slug))
        return [t for _, t in scored[:limit]]

    async def execute(
        self,
        tenant_id: UUID,
        tool: ToolInfo,
        arguments: dict[str, Any],
        *,
        provider_connection_id: str | None,
    ) -> ExecutionResult:
        fake = _TOOLS_BY_SLUG.get(tool.slug)
        if fake is None:
            return ExecutionResult(False, error=f"Unknown tool {tool.slug}.")
        try:
            validate_arguments(fake.info.input_schema, arguments)
            data = await fake.handler(tenant_id, arguments)
        except ToolFailure as exc:
            return ExecutionResult(False, error=str(exc))
        return ExecutionResult(True, data=data)
