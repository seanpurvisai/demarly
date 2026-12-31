"""The built-in router, used until `demarly.features.desk.routing` is installed. Rules only:

1. A message that starts with `@agent-name` goes to that agent: as the answer or follow-up when
   that agent has an open handoff in the thread, otherwise as a new handoff.
2. A reply in a thread with one open handoff goes to that handoff: as the answer when the agent
   is waiting for one, otherwise as a follow-up. When several open handoffs could take the reply,
   the owner is asked to name the agent with `@agent-name`.
3. Anything else gets an orchestrator message saying that no router is installed.

It is safe to run twice for the same message (the routing job may be retried after a crash).
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from demarly import db
from demarly.core import services

from . import service

CREATE_HANDOFF = "demarly.features.handoffs.service.create_handoff"
ANSWER_HANDOFF = "demarly.features.handoffs.service.answer_handoff"
ADD_FOLLOW_UP = "demarly.features.handoffs.service.add_follow_up"

_OPEN = ("queued", "sent", "accepted", "working", "needs_input")
_SEPARATORS = re.compile(r"[\s_\-]+")


def _slug(text: str) -> str:
    return _SEPARATORS.sub("-", text.strip().lower()).strip("-")


def match_mention(text: str, agents: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str, str]:
    """Parse a leading `@mention`. Returns `(agent, rest, mention)`.

    A name with spaces can be written as it is, or with hyphens or underscores (`@Mailbox demo`,
    `@mailbox-demo`). The longest matching name wins. `agent` is None when nobody matches; `mention`
    is then the first word after the `@`.
    """
    body = text.lstrip()
    if not body.startswith("@"):
        return None, text, ""
    after = body[1:]
    best: tuple[dict[str, Any], int] | None = None
    for agent in agents:
        name = agent["name"].strip()
        for variant in {name, name.replace(" ", "-"), name.replace(" ", "_"), name.replace(" ", "")}:
            if not variant or not after.lower().startswith(variant.lower()):
                continue
            tail = after[len(variant) :]
            if tail and (tail[0].isalnum() or tail[0] in "_-"):
                continue  # `@Hermes2` is not `@Hermes`
            if best is None or len(variant) > best[1]:
                best = (agent, len(variant))
    if best is None:
        word = re.split(r"[\s,:;]", after, maxsplit=1)[0]
        return None, after[len(word) :].strip(), word
    agent, length = best
    rest = after[length:].lstrip(" \t,:;-").strip()
    return agent, rest, after[:length]


def title_of(brief: str) -> str:
    line = next((ln.strip() for ln in brief.splitlines() if ln.strip()), "")
    return line[:80] + ("..." if len(line) > 80 else "")


async def _reply(tenant_id: UUID, thread_id: UUID, message: dict[str, Any], body: str, notice: str) -> None:
    """One orchestrator reply per user message, even if routing runs twice."""
    already = await db.fetchval(
        """
        SELECT 1 FROM messages
        WHERE tenant_id = $1 AND thread_id = $2 AND kind = 'orchestrator' AND data->>'reply_to' = $3
        """,
        tenant_id,
        thread_id,
        str(message["id"]),
    )
    if already:
        return
    await service.append_message(
        tenant_id,
        thread_id,
        kind="orchestrator",
        body=body,
        data={"reply_to": str(message["id"]), "notice": notice},
        author_type="orchestrator",
    )


def _names(agents: list[dict[str, Any]]) -> str:
    workers = [a["name"] for a in agents if not a["is_orchestrator"]]
    if not workers:
        return "No agents are connected yet. Connect one under Agents."
    shown = ", ".join(f"@{name.replace(' ', '-')}" for name in workers[:10])
    more = f" and {len(workers) - 10} more" if len(workers) > 10 else ""
    return f"Agents you can mention: {shown}{more}."


async def _deliver(tenant_id: UUID, handoff: dict[str, Any], text: str, message: dict[str, Any]) -> None:
    """Answer a waiting question, or add a follow-up to another open handoff."""
    if handoff["state"] == "needs_input":
        await services.call(
            ANSWER_HANDOFF,
            tenant_id,
            handoff["id"],
            text=text,
            answered_by=message["author_id"],
            message_id=message["id"],
            post_to_thread=False,
        )
    else:
        await services.call(
            ADD_FOLLOW_UP,
            tenant_id,
            handoff["id"],
            text=text,
            created_by=message["author_id"],
            message_id=message["id"],
        )


async def _open_handoffs(
    tenant_id: UUID, thread_id: UUID, *, agent_id: UUID | None = None
) -> list[dict[str, Any]]:
    """Open handoffs in the thread, newest first. `agent_id` narrows them to one worker."""
    return await db.fetch(
        """
        SELECT id, state, question_at, idempotency_key FROM handoffs
        WHERE tenant_id = $1 AND thread_id = $2 AND state = ANY($3::text[])
          AND ($4::uuid IS NULL OR agent_id = $4)
        ORDER BY created_at DESC, number DESC
        """,
        tenant_id,
        thread_id,
        list(_OPEN),
        agent_id,
    )


async def route_message(tenant_id: UUID, thread_id: UUID, message: dict[str, Any]) -> None:
    text = message["body"].strip()
    agents = await db.fetch(
        """
        SELECT id, name, is_orchestrator FROM agents
        WHERE tenant_id = $1 AND archived_at IS NULL ORDER BY lower(name)
        """,
        tenant_id,
    )
    handoffs_installed = services.available(CREATE_HANDOFF)

    if handoffs_installed:
        # Already consumed by an earlier run of this job?
        consumed = await db.fetchval(
            """
            SELECT 1 FROM handoffs h
            WHERE h.tenant_id = $1 AND h.thread_id = $2
              AND (h.answer_message_id = $3
                   OR EXISTS (SELECT 1 FROM handoff_follow_ups f
                              WHERE f.tenant_id = h.tenant_id AND f.handoff_id = h.id AND f.message_id = $3))
            LIMIT 1
            """,
            tenant_id,
            thread_id,
            message["id"],
        )
        if consumed:
            return

    if text.startswith("@"):
        agent, rest, mention = match_mention(text, agents)
        if agent is None:
            await _reply(
                tenant_id, thread_id, message, f"There is no agent called @{mention}. {_names(agents)}", "unknown_agent"
            )
            return
        if not agent["is_orchestrator"]:
            if not rest:
                await _reply(
                    tenant_id,
                    thread_id,
                    message,
                    f"Tell {agent['name']} what to do: write the task after the mention.",
                    "empty_brief",
                )
                return
            if not handoffs_installed:
                await _reply(tenant_id, thread_id, message, "Handoffs are not installed in this build.", "no_handoffs")
                return
            mine = await _open_handoffs(tenant_id, thread_id, agent_id=agent["id"])
            if any(row["idempotency_key"] == f"msg:{message['id']}" for row in mine):
                return  # this message already created that handoff (retried job)
            waiting = sorted((row for row in mine if row["state"] == "needs_input"), key=lambda row: row["question_at"])
            if waiting or mine:
                await _deliver(tenant_id, waiting[0] if waiting else mine[0], rest, message)
                return
            await services.call(
                CREATE_HANDOFF,
                tenant_id,
                agent_id=agent["id"],
                title=title_of(rest),
                brief=rest,
                thread_id=thread_id,
                created_by_type="orchestrator",
                idempotency_key=f"msg:{message['id']}",
            )
            return

    if handoffs_installed:
        open_handoffs = await _open_handoffs(tenant_id, thread_id)
        asking = sorted((h for h in open_handoffs if h["state"] == "needs_input"), key=lambda h: h["question_at"])
        if len(asking) == 1:
            await _deliver(tenant_id, asking[0], text, message)
            return
        if len(asking) > 1:
            await _reply(
                tenant_id,
                thread_id,
                message,
                "More than one agent is waiting for an answer. "
                "Start your reply with @agent-name to answer the right one.",
                "choose_agent",
            )
            return
        if len(open_handoffs) == 1:
            await _deliver(tenant_id, open_handoffs[0], text, message)
            return
        if open_handoffs:
            await _reply(
                tenant_id,
                thread_id,
                message,
                "Several handoffs are open. Start your reply with @agent-name to continue the right one.",
                "choose_agent",
            )
            return

    await _reply(
        tenant_id,
        thread_id,
        message,
        "No router is installed yet, so I cannot pick an agent for you. "
        f"Start your message with @agent-name to hand it to that agent. {_names(agents)}",
        "no_router",
    )
