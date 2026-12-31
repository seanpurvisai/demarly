import re
from dataclasses import dataclass
from datetime import timedelta
from time import perf_counter
from typing import Any
from uuid import UUID

from demarly import db
from demarly.activity import log_activity
from demarly.core import services
from demarly.errors import BadRequest, Conflict, NotFound
from demarly.events import publish, thread_topic
from demarly.safety import sanitize_inline

from . import model, settings
from .cards import Card, load_cards
from .rules import OpenHandoff, ThreadContext, answer_intent, decide, fixed_decision, rank
from .schemas import Decision, RouterTestResult

_DESK = "demarly.features.desk.service"
_HANDOFFS = "demarly.features.handoffs.service"
_SEARCH = "demarly.features.knowledge.service.search"
_OPEN = ["queued", "sent", "accepted", "working", "needs_input"]


@dataclass(frozen=True)
class Evaluation:
    decision: Decision
    used_model: bool = False
    kb_queries: tuple[str, ...] = ()


async def evaluate(
    text: str, thread: ThreadContext, cards: list[Card], config: settings.Config, *, tenant_id: UUID | None = None
) -> Evaluation:
    if fixed := fixed_decision(text, thread, cards, suggest_broadcast=config.mode != "model"):
        return Evaluation(fixed)
    if config.mode != "model" or not any(card.routable for card in cards):
        return Evaluation(decide(text, thread, cards))
    ranked = rank(text, cards)
    shortlist = ranked[:5] if len(cards) > 8 else ranked
    result = await model.classify(config, text, thread, [item.card for item in shortlist])
    decision = decide(
        text,
        thread,
        cards,
        recommendation=result.recommendation,
        attempted_model=True,
        threshold=config.confidence_threshold,
    )
    if tenant_id is not None:
        await db.execute(
            """
            INSERT INTO usage_events (tenant_id, kind, provider, model, input_tokens,
                                      output_tokens, cached_tokens, details)
            VALUES ($1, 'router', 'openai_compatible', $2, $3, $4, $5, $6)
            """,
            tenant_id,
            config.model,
            result.input_tokens,
            result.output_tokens,
            result.cached_tokens,
            {"outcome": result.outcome, "decision": decision.reason},
        )
    queries = ()
    if decision.reason == "model" and decision.action == "answer" and result.recommendation:
        queries = tuple(query.strip()[:500] for query in result.recommendation.kb_queries if query.strip())
    return Evaluation(decision, True, queries)


async def _thread_context(
    tenant_id: UUID, thread_id: UUID, *, message: dict | None = None
) -> ThreadContext:
    thread = await services.call(f"{_DESK}.get_thread", tenant_id, thread_id)
    if thread is None:
        raise NotFound("Thread not found.")
    summary = await services.call(
        f"{_DESK}.thread_summary",
        tenant_id,
        thread_id,
        before=message["created_at"] - timedelta(microseconds=1) if message else None,
    )
    rows = await services.call(f"{_HANDOFFS}.list_handoffs", tenant_id, thread_id=thread_id, states=_OPEN, limit=100)
    rows = [row for row in rows if row["agent_id"] is not None]
    # Waiting questions first, oldest question first; then the other open handoffs, newest first.
    waiting = sorted(
        (row for row in rows if row["state"] == "needs_input" and row.get("question")),
        key=lambda row: row["question"]["asked_at"],
    )
    others = [row for row in rows if not (row["state"] == "needs_input" and row.get("question"))]
    # One target per agent: its oldest waiting question, else its newest other open handoff.
    seen: set[str] = set()
    ordered = []
    for row in [*waiting, *others]:
        agent_id = str(row["agent_id"])
        if agent_id not in seen:
            seen.add(agent_id)
            ordered.append(row)
    handoffs = tuple(
        OpenHandoff(
            handoff_id=str(row["id"]),
            agent_id=str(row["agent_id"]),
            state=row["state"],
            title=row.get("title") or "",
            question=(row.get("question") or {}).get("text") or "",
        )
        for row in ordered
    )
    return ThreadContext(summary, handoffs[0].agent_id if handoffs else None, handoffs)


async def test_message(tenant_id: UUID, message: str, thread_id: UUID | None) -> RouterTestResult:
    started = perf_counter()
    thread = await _thread_context(tenant_id, thread_id) if thread_id else ThreadContext()
    cards = await load_cards(tenant_id)
    config, _ = await settings.load(tenant_id)
    evaluation = await evaluate(message, thread, cards, config, tenant_id=tenant_id)
    return RouterTestResult(
        decision=evaluation.decision,
        latency_ms=round((perf_counter() - started) * 1000),
        used_model=evaluation.used_model,
    )


async def _search(tenant_id: UUID, queries: tuple[str, ...], *, limit: int = 5) -> list[Any]:
    by_citation = {}
    for query in dict.fromkeys(queries):
        if query:
            for hit in await services.call(_SEARCH, tenant_id, query, limit=limit):
                by_citation.setdefault(hit.citation_id, hit)
        if len(by_citation) >= limit:
            break
    return list(by_citation.values())[:limit]


async def _create_handoffs(
    tenant_id: UUID,
    thread_id: UUID,
    message: dict,
    cards: list[Card],
    brief: str,
    thread: ThreadContext,
    *,
    keyed: bool | None = None,
) -> list[dict]:
    hits = await _search(tenant_id, (message["body"],))
    if not hits and brief != message["body"]:
        hits = await _search(tenant_id, (brief,))
    first_line = brief.splitlines()[0].strip()
    title = first_line[:80] + ("..." if len(first_line) > 80 else "")
    context = {
        "thread_summary": thread.summary,
        "citations": [hit.citation_id for hit in hits],
        "citation_titles": {hit.citation_id: hit.page_title for hit in hits},
    }
    key = f"msg:{message['id']}"
    split = len(cards) > 1 if keyed is None else keyed
    return [
        await services.call(
            f"{_HANDOFFS}.create_handoff",
            tenant_id,
            agent_id=UUID(card.agent_id),
            title=title,
            brief=brief,
            thread_id=thread_id,
            context=context,
            idempotency_key=f"{key}:{card.agent_id}" if split else key,
        )
        for card in cards
    ]


async def _reply(
    tenant_id: UUID, thread_id: UUID, message_id: UUID, body: str, *, kind: str = "orchestrator", data: dict
) -> None:
    await services.call(
        f"{_DESK}.append_message",
        tenant_id,
        thread_id,
        kind=kind,
        body=body,
        data={"reply_to": str(message_id), **data},
        author_type="orchestrator",
    )


def _markdown(text: str, max_length: int = 300) -> str:
    return re.sub(r"([\\\x60*_{}\[\]()<>#+.!|~])", r"\\\1", sanitize_inline(text, max_length))


async def _answer(tenant_id: UUID, evaluation: Evaluation, cards: list[Card]) -> tuple[str, list[str]]:
    intent = answer_intent(evaluation.decision.brief)
    kind, query = intent or ("kb", "")
    if kind == "agents":
        lines = [
            f"- **{_markdown(card.name)}** · {_markdown(card.status.replace('_', ' '))} · {_markdown(card.location)}"
            for card in cards
        ]
        return "\n".join(lines) or "No agents are connected yet.", []
    if kind == "status":
        rows = await services.call(f"{_HANDOFFS}.list_handoffs", tenant_id, states=[*_OPEN, "stop_requested"])
        waiting = await services.call("demarly.features.handoffs.needs_you.needs_you", tenant_id)
        in_flight = [row for row in rows if row["state"] != "needs_input"]
        flight_lines = [
            f"- **{row['display_id']}** · {_markdown(row['agent_name'] or 'Unassigned')} · "
            f"{row['state'].replace('_', ' ')} · {_markdown(row['title'])}"
            for row in in_flight
        ]
        wait_lines = [f"- {_markdown(item['title'])}" for item in waiting["items"]]
        return (
            "**In flight**\n\n"
            + ("\n".join(flight_lines) or "No handoffs are in flight.")
            + "\n\n**Needs you**\n\n"
            + ("\n".join(wait_lines) or "Nothing is waiting for you."),
            [],
        )
    queries = evaluation.kb_queries or ((query,) if query else ())
    if not queries:
        return "What would you like to look up in the knowledge base?", []
    hits = await _search(tenant_id, queries)
    if not hits:
        return "I found no matching records in the knowledge base.", []
    blocks = [
        f"**{_markdown(hit.page_title)}** · `{hit.citation_id}`\n\n> {_markdown(hit.snippet or hit.text, 420)}"
        for hit in hits
    ]
    return "\n\n".join(blocks), [hit.citation_id for hit in hits]


def _reason(card: Card, terms: tuple[str, ...]) -> str:
    if not card.routable:
        return f"{card.name} is {card.status}. Confirm to queue this handoff."
    if terms:
        return "Matches " + ", ".join(terms[:4]) + "."
    return card.title or "Connected agent."


async def _clarify(tenant_id: UUID, thread_id: UUID, message: dict, decision: Decision, cards: list[Card]) -> None:
    by_id = {card.agent_id: card for card in cards}
    terms = {item.card.agent_id: item.terms for item in rank(decision.brief, cards)}
    candidates = []
    for item in decision.candidates:
        card = by_id[item.agent_id]
        candidates.append(
            {
                **item.model_dump(),
                "title": card.title,
                "where": card.where,
                "reason": _reason(card, terms.get(card.agent_id, ())),
            }
        )
    offer_all = bool(decision.brief) and any(card.broadcast_eligible for card in cards)
    if len(candidates) == 1 and not by_id[candidates[0]["agent_id"]].routable:
        body = candidates[0]["reason"]
    elif not decision.brief:
        body = "Add the task after the agent mention."
    elif decision.reason == "mention":
        body = "That agent mention did not match a connected agent."
    elif candidates or offer_all:
        body = "Which agent should take this?"
    else:
        body = "No agents are available to route this. Check the roster in Agents."
    await _reply(
        tenant_id,
        thread_id,
        message["id"],
        body,
        kind="choice",
        data={
            "candidates": candidates,
            "original_message_id": str(message["id"]),
            "brief": decision.brief,
            "offer_all_agents": offer_all,
            "suggest_all_agents": offer_all and decision.suggest_all_agents,
        },
    )


def _reply_reason(handoff: OpenHandoff) -> str:
    if handoff.waiting:
        question = sanitize_inline(handoff.question, 180).strip()
        return f"Waiting for an answer: {question}" if question else "Waiting for an answer."
    title = sanitize_inline(handoff.title, 120).strip()
    return f"Open handoff: {title}" if title else "Open handoff."


async def _clarify_reply(
    tenant_id: UUID, thread_id: UUID, message: dict, decision: Decision, thread: ThreadContext, cards: list[Card]
) -> None:
    """Several open handoffs could take this reply: let the owner pick which one gets it."""
    by_id = {card.agent_id: card for card in cards}
    handoffs: dict[str, OpenHandoff] = {}
    for handoff in thread.open_handoffs:
        handoffs.setdefault(handoff.agent_id, handoff)
    candidates = []
    reply_handoffs = {}
    for item in decision.candidates:
        card = by_id.get(item.agent_id)
        handoff = handoffs.get(item.agent_id)
        if card is None or handoff is None or not handoff.handoff_id:
            continue
        reply_handoffs[card.agent_id] = handoff.handoff_id
        candidates.append(
            {
                "agent_id": card.agent_id,
                "name": item.name,
                "score": None,
                "title": card.title,
                "where": card.where,
                "reason": _reply_reason(handoff),
            }
        )
    if not candidates:
        await _clarify(tenant_id, thread_id, message, decision, cards)
        return
    await _reply(
        tenant_id,
        thread_id,
        message["id"],
        "Which agent should receive this reply?",
        kind="choice",
        data={
            "candidates": candidates,
            "original_message_id": str(message["id"]),
            "brief": decision.brief,
            "offer_all_agents": False,
            "suggest_all_agents": False,
            "reply_handoffs": reply_handoffs,
        },
    )


async def _acknowledge(
    tenant_id: UUID,
    thread_id: UUID,
    message_id: UUID,
    card: Card,
    handoff: dict,
    decision_reason: str,
    *,
    reply: bool = False,
) -> None:
    name = sanitize_inline(card.name)
    where = sanitize_inline(card.location)
    why = {
        "mention": "you mentioned this agent",
        "follow_up": "it is the open handoff",
        "single_agent": "it is the only available agent",
        "model": "its capabilities match your request",
        "keyword": "its card matched your request",
        "fallback": "its card matched your request",
        "choice": "you selected this agent",
    }[decision_reason]
    if decision_reason == "follow_up" or reply:
        body = f"Added your reply to {name} {where} because {why}."
    elif not card.routable:
        body = f"Queued for {name} {where} as confirmed, while the agent is {card.status}."
    else:
        body = f"Sent to {name} {where} because {why}."
    await _reply(tenant_id, thread_id, message_id, body, data={"handoff_id": str(handoff["id"])})


async def _follow_up(tenant_id: UUID, handoff: dict, message: dict, brief: str) -> dict:
    state = await db.fetchval(
        "SELECT state FROM handoffs WHERE tenant_id = $1 AND id = $2 FOR UPDATE",
        tenant_id,
        handoff["id"],
    )
    if state not in _OPEN:
        raise Conflict("This handoff is no longer open.", code="handoff_closed")
    if state == "needs_input":
        return await services.call(
            f"{_HANDOFFS}.answer_handoff",
            tenant_id,
            handoff["id"],
            text=brief,
            answered_by=message["author_id"],
            message_id=message["id"],
            post_to_thread=False,
        )
    return await services.call(
        f"{_HANDOFFS}.add_follow_up",
        tenant_id,
        handoff["id"],
        text=brief,
        created_by=message["author_id"],
        message_id=message["id"],
    )


async def _deliver(
    tenant_id: UUID, thread_id: UUID, message: dict, thread: ThreadContext, card: Card, brief: str, reason: str
) -> tuple[dict, str]:
    """The selected agent's open handoff takes the reply; otherwise a new handoff is created."""
    handoff = next((item for item in thread.open_handoffs if item.agent_id == card.agent_id), None)
    if handoff is not None:
        delivered = await _follow_up(tenant_id, {"id": UUID(handoff.handoff_id)}, message, brief)
        return delivered, "follow_up"
    (created,) = await _create_handoffs(tenant_id, thread_id, message, [card], brief, thread)
    return created, reason


async def _apply_decision(
    tenant_id: UUID,
    thread_id: UUID,
    message: dict,
    thread: ThreadContext,
    cards: list[Card],
    evaluation: Evaluation,
) -> None:
    decision = evaluation.decision
    if decision.action == "answer":
        body, citations = await _answer(tenant_id, evaluation, cards)
        await _reply(tenant_id, thread_id, message["id"], body, data={"citations": citations})
    elif decision.action == "clarify":
        if decision.reply:
            await _clarify_reply(tenant_id, thread_id, message, decision, thread, cards)
        else:
            await _clarify(tenant_id, thread_id, message, decision, cards)
    elif decision.agent_ids:
        by_id = {card.agent_id: card for card in cards}
        targets = [by_id[agent_id] for agent_id in decision.agent_ids]
        open_by_agent: dict[str, OpenHandoff] = {}
        for handoff in thread.open_handoffs:
            open_by_agent.setdefault(handoff.agent_id, handoff)
        fresh = [card for card in targets if card.agent_id not in open_by_agent]
        created = (
            await _create_handoffs(
                tenant_id, thread_id, message, fresh, decision.brief, thread, keyed=len(targets) > 1
            )
            if fresh
            else []
        )
        new_by_agent = {card.agent_id: handoff for card, handoff in zip(fresh, created, strict=True)}
        for card in targets:
            existing = open_by_agent.get(card.agent_id)
            if existing is not None:
                handoff = await _follow_up(tenant_id, {"id": UUID(existing.handoff_id)}, message, decision.brief)
                reason = "follow_up"
            else:
                handoff, reason = new_by_agent[card.agent_id], decision.reason
            await _acknowledge(tenant_id, thread_id, message["id"], card, handoff, reason)
    else:
        card = next(card for card in cards if card.agent_id == decision.agent_id)
        handoff, reason = await _deliver(tenant_id, thread_id, message, thread, card, decision.brief, decision.reason)
        await _acknowledge(tenant_id, thread_id, message["id"], card, handoff, reason)
    await log_activity(
        tenant_id,
        actor_type="orchestrator",
        action="orchestrator.routed",
        entity_type="message",
        entity_id=message["id"],
        details={"decision": decision.action, "reason": decision.reason},
    )


async def route_message(tenant_id: UUID, thread_id: UUID, message: dict) -> None:
    """Route a stored user message. The handoff, reply marker and route log commit together."""
    failure = None
    async with db.transaction():
        await db.advisory_xact_lock(f"orchestrator.thread:{tenant_id}:{thread_id}")
        stored = await db.fetchrow(
            "SELECT * FROM messages WHERE tenant_id = $1 AND thread_id = $2 AND id = $3 AND kind = 'user'",
            tenant_id,
            thread_id,
            message["id"],
        )
        if stored is None:
            raise NotFound("Message not found.")
        message = stored
        if await db.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM messages
                WHERE tenant_id = $1 AND thread_id = $2 AND kind IN ('orchestrator', 'choice')
                  AND data->>'reply_to' = $3
            ) OR EXISTS (
                SELECT 1 FROM handoffs h
                WHERE h.tenant_id = $1 AND h.thread_id = $2
                  AND (h.idempotency_key = 'msg:' || $3 OR h.idempotency_key LIKE 'msg:' || $3 || ':%'
                    OR h.answer_message_id = $4
                    OR EXISTS (
                        SELECT 1 FROM handoff_follow_ups f
                        WHERE f.tenant_id = $1 AND f.handoff_id = h.id AND f.message_id = $4
                    ))
            )
            """,
            tenant_id,
            thread_id,
            str(message["id"]),
            message["id"],
        ):
            return
        cards = await load_cards(tenant_id)
        thread = await _thread_context(tenant_id, thread_id, message=message)
        config, _ = await settings.load(tenant_id)
        evaluation = await evaluate(message["body"], thread, cards, config, tenant_id=tenant_id)
        try:
            # Keep the already-incurred model usage if applying its decision fails.
            async with db.transaction():
                await _apply_decision(tenant_id, thread_id, message, thread, cards, evaluation)
        except Exception as exc:
            failure = exc
    if failure is not None:
        raise failure


async def resolve_choice(tenant_id: UUID, message_id: UUID, agent_id: UUID | str) -> dict:
    async with db.transaction():
        choice = await db.fetchrow(
            """
            SELECT * FROM messages WHERE tenant_id = $1 AND id = $2 AND kind = 'choice'
              AND author_type = 'orchestrator' FOR UPDATE
            """,
            tenant_id,
            message_id,
        )
        if choice is None:
            raise NotFound("Choice not found.")
        data = choice["data"]
        if data.get("resolved"):
            raise Conflict("This choice has already been resolved.", code="choice_resolved")
        cards = await load_cards(tenant_id)
        if agent_id == "all":
            if not data.get("offer_all_agents"):
                raise BadRequest("All agents was not offered in this choice.", code="invalid_choice")
            targets = [card for card in cards if card.broadcast_eligible]
            if not targets:
                raise Conflict("No connected agents are available.", code="no_available_agents")
        else:
            card = next((card for card in cards if card.agent_id == str(agent_id)), None)
            if card is None:
                raise NotFound("Agent not found.")
            if not any(item["agent_id"] == card.agent_id for item in data.get("candidates", [])):
                raise BadRequest("Select one of the agents offered in this choice.", code="invalid_choice")
            targets = [card]
        thread_id = choice["thread_id"]
        original = await db.fetchrow(
            "SELECT * FROM messages WHERE tenant_id = $1 AND thread_id = $2 AND id = $3 AND kind = 'user'",
            tenant_id,
            thread_id,
            UUID(data["original_message_id"]),
        )
        if original is None:
            raise NotFound("Original message not found.")
        thread = await _thread_context(tenant_id, thread_id, message=original)
        reply_handoffs = data.get("reply_handoffs") or {}
        if reply_handoffs:
            (card,) = targets
            handoff_id = reply_handoffs.get(card.agent_id)
            if not handoff_id:
                raise BadRequest("Select one of the agents offered in this choice.", code="invalid_choice")
            handoff = await _follow_up(tenant_id, {"id": UUID(str(handoff_id))}, original, data["brief"])
            data = {
                **data,
                "resolved": {
                    "agent_id": card.agent_id,
                    "agent_name": card.name,
                    "handoff_id": handoff["public_id"],
                },
                "handoff_id": str(handoff["id"]),
            }
            await db.execute(
                "UPDATE messages SET data = $3 WHERE tenant_id = $1 AND id = $2", tenant_id, message_id, data
            )
            await _acknowledge(tenant_id, thread_id, message_id, card, handoff, "choice", reply=True)
            updated = await services.call(f"{_DESK}.get_message", tenant_id, message_id)
            await publish(tenant_id, thread_topic(thread_id), {"message": updated}, event="message")
            return {"handoff": handoff}
        handoffs = await _create_handoffs(tenant_id, thread_id, original, targets, data["brief"], thread)
        if agent_id == "all":
            data = {**data, "resolved": {"agent_id": "all", "agent_name": "All agents"}}
        else:
            (handoff,) = handoffs
            data = {
                **data,
                "resolved": {
                    "agent_id": str(agent_id),
                    "agent_name": targets[0].name,
                    "handoff_id": handoff["public_id"],
                },
                "handoff_id": str(handoff["id"]),
            }
        await db.execute("UPDATE messages SET data = $3 WHERE tenant_id = $1 AND id = $2", tenant_id, message_id, data)
        for card, handoff in zip(targets, handoffs, strict=True):
            await _acknowledge(tenant_id, thread_id, message_id, card, handoff, "choice")
        updated = await services.call(f"{_DESK}.get_message", tenant_id, message_id)
        # A live update can replace an existing card without allocating a new message sequence.
        await publish(tenant_id, thread_topic(thread_id), {"message": updated}, event="message")
        return {"handoffs": handoffs} if agent_id == "all" else {"handoff": handoffs[0]}
