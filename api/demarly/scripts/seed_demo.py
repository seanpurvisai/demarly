"""Fill a separate database with a realistic sample workspace.

Fieldnote, its people, customers, competitors, creators and venues are all fictional; every address
uses example.com. Connector results come from the offline demo provider (`CONNECTORS_DEMO=1`).

    uv run python -m demarly.scripts.seed_demo --database demarly_demo

Creates the database if needed, migrates it, and refuses to touch one that already has agents
(other than the orchestrator), unless --reset is given, which drops and recreates it. Everything
goes through the app's own services, so the Desk, handoffs, knowledge graph and activity look like
real use. Run the stack against it with:

    $env:CONNECTORS_DEMO = "1"; $env:DEMARLY_MANAGED_AGENTS_PROVIDER = "fake"
    uv run python -m demarly.scripts.dev --database demarly_demo
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

DAY = timedelta(days=1)


def _now() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------------------------
# Roster
# --------------------------------------------------------------------------------------------

# name, title, product, link (shared key or None for its own), reports_to, capabilities, scopes,
# last seen (minutes ago, None = offline)
ROSTER = [
    (
        "Claude Duet",
        "Chief of staff",
        "claude_duet",
        None,
        None,
        "Long-form writing, investor updates, meeting notes, briefs and planning docs.",
        "full",
        3,
    ),
    (
        "Claude",
        "Knowledge base editor",
        "claude",
        None,
        "Claude Duet",
        "Keeps knowledge pages current, merges duplicates, proposes edits with citations.",
        "kb",
        18,
    ),
    (
        "Hermes",
        "Analyst (own VPS)",
        "hermes",
        None,
        "Claude Duet",
        "Long-running analysis of spreadsheets, Drive documents and survey data; pricing and cohort models.",
        "full",
        6,
    ),
    (
        "OpenAI Dot",
        "Inbox and calendar",
        "openai_dot",
        None,
        "Claude Duet",
        "Triage email, schedule meetings, book travel and venues, chase replies.",
        "full",
        1,
    ),
    (
        "Muse",
        "Creative director",
        "muse",
        None,
        None,
        "Visual concepts, landing pages, launch imagery and brand consistency reviews.",
        "full",
        12,
    ),
    (
        "Grok Bot",
        "Lead, Grok team",
        "grok_bot",
        "grok",
        None,
        "Runs the Grok team: splits research, listening and posting work across its subagents.",
        "full",
        2,
    ),
    (
        "Researcher",
        "Grok subagent: research",
        "grok_bot",
        "grok",
        "Grok Bot",
        "Deep research on X, Reddit, trade forums and the web; returns sourced summaries.",
        "full",
        2,
    ),
    (
        "Competitor Analyst",
        "Grok subagent: competitors",
        "grok_bot",
        "grok",
        "Grok Bot",
        "Weekly sweep of competitor pricing pages, launches, hiring and social posts.",
        "full",
        7,
    ),
    (
        "Social Listener",
        "Grok subagent: listening",
        "grok_bot",
        "grok",
        "Grok Bot",
        "Monitors X and Reddit for mentions of Fieldnote, competitors and dispatch pain.",
        "full",
        4,
    ),
    (
        "Post Writer",
        "Grok subagent: posts",
        "grok_bot",
        "grok",
        "Grok Bot",
        "Drafts threads and posts for X and LinkedIn in the brand voice.",
        "full",
        9,
    ),
]

# Demarly-managed agents (run on their own computer; drawn with the thread-node emblem).
# name, title, reports_to, capabilities, emblem colour, model, last seen (minutes ago)
MANAGED = [
    (
        "Mercer",
        "Brand deals",
        None,
        "Finds trade creators and partners, pitches sponsorships by email and DM, negotiates terms.",
        "coral",
        "demo-claude",
        4,
    ),
    (
        "Relay",
        "Lead outreach",
        None,
        "Builds prospect lists, runs cold email and LinkedIn and Instagram DM sequences, books demos.",
        "cobalt",
        "demo-grok",
        2,
    ),
    (
        "Ledger",
        "Finance and metrics",
        "Claude Duet",
        "Stripe and HubSpot reconciliation, Friday metrics digest, churn and MRR analysis.",
        "jade",
        "demo-claude",
        25,
    ),
    (
        "Harbor",
        "Support triage",
        None,
        "Tags and summarizes Zendesk tickets, drafts replies, flags at-risk accounts.",
        "sky",
        "demo-claude",
        5,
    ),
    (
        "Sentinel",
        "Incident watch",
        None,
        "Watches Sentry and status checks, opens incident channels, drafts status updates.",
        "crimson",
        "demo-grok",
        1,
    ),
]

# agent, routine name, instructions, schedule
ROUTINES = [
    (
        "Ledger",
        "Friday metrics digest",
        "Pull MRR, net new MRR, logo churn and cash from Stripe and the model sheet. Post the digest to "
        "#metrics using the Metrics dashboard definitions page. Flag any account whose health dropped.",
        {"kind": "weekly", "time": "08:00", "days": [5]},
    ),
    (
        "Sentinel",
        "Morning incident check",
        "Review new Sentry issues and failed status checks since yesterday. Summarize anything above SEV3 "
        "and propose a status update; never post without approval.",
        {"kind": "weekdays", "time": "07:30"},
    ),
]

SCOPES = {
    "full": ["kb:read", "kb:write", "connectors:read", "connectors:write", "handoffs:work", "handoffs:delegate"],
    "kb": ["kb:read", "kb:write", "handoffs:work"],
    "research": ["kb:read", "connectors:read", "handoffs:work"],
}

# product -> (link kind, link label)
LINKS = {
    "claude_duet": ("claude", "Claude Duet"),
    "claude": ("claude", "Claude"),
    "openai_dot": ("chatgpt", "OpenAI Dot"),
    "muse": ("muse", "Muse"),
    "hermes": ("hermes", "Hermes · Personal VPS"),
    "grok_bot": ("grok", "Grok Bot team"),
    "custom": ("custom", "{name}"),
}

# toolkit, account label, tool mode, connected days ago, last used hours ago, status
CONNECTIONS = [
    ("gmail", "ops@fieldnote.example.com", "read_write", 41, 0.3, "active"),
    ("googlecalendar", "ops@fieldnote.example.com", "read_write", 41, 1.2, "active"),
    ("slack", "Fieldnote workspace", "read_write", 40, 0.1, "active"),
    ("notion", "Fieldnote HQ", "read_write", 38, 5, "active"),
    ("hubspot", "Fieldnote (portal 4417)", "read_write", 36, 0.4, "active"),
    ("linear", "Fieldnote engineering", "read_write", 35, 0.8, "active"),
    ("github", "fieldnote-demo", "read", 35, 3, "active"),
    ("zendesk", "Fieldnote support desk", "read_write", 30, 0.5, "active"),
    ("stripe", "Fieldnote, Inc.", "read", 29, 20, "active"),
    ("googledrive", "ops@fieldnote.example.com", "read_write", 28, 6, "active"),
    ("figma", "Fieldnote design", "read", 21, 9, "active"),
    ("sentry", "fieldnote-prod", "read_write", 20, 0.2, "active"),
    ("googlesheets", "ops@fieldnote.example.com", "read_write", 18, 4, "active"),
    ("mailchimp", "Fieldnote newsletter", "read_write", 14, 70, "active"),
    ("linkedin", "Sam Keller (Fieldnote)", "read_write", 9, 0.6, "active"),
    ("instagram", "@fieldnote.hq", "read_write", 8, 0.9, "active"),
    ("youtube", "Fieldnote", "read", 8, 30, "active"),
    ("airtable", "Content tracker", "read_write", 6, None, "expired"),
    ("quickbooks", "Fieldnote, Inc.", "read_write", 0, None, "pending"),
]

# agent -> toolkits its link may use (grants). Grok subagents share the Grok Bot link.
GRANTS = {
    "Claude Duet": ["gmail", "googlecalendar", "slack", "notion", "googledrive", "hubspot"],
    "Claude": ["notion", "googledrive"],
    "Hermes": ["googledrive", "googlesheets", "notion"],
    "OpenAI Dot": ["gmail", "googlecalendar", "slack"],
    "Muse": ["figma", "notion", "googledrive"],
    "Grok Bot": ["notion", "googledrive", "slack", "linkedin", "youtube"],
}


# --------------------------------------------------------------------------------------------
# Seeding
# --------------------------------------------------------------------------------------------


class Seeder:
    roster_rows = ROSTER
    managed_rows = MANAGED
    connections = CONNECTIONS
    grants = GRANTS
    workspace = "Fieldnote"
    timezone = "America/Phoenix"
    writers = ("Claude", "Claude Duet", "Competitor Analyst", "Harbor", "Ledger")

    def __init__(self, tenant_id: UUID, user_id: UUID, principal: Any = None) -> None:
        self.principal = principal
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.agents: dict[str, dict] = {}
        self.links: dict[str, dict] = {}
        self.pages: dict[str, UUID] = {}

    # --- agents ---------------------------------------------------------------------------

    async def roster(self) -> None:
        from demarly import db
        from demarly.activity import log_activity
        from demarly.features.agents import service as agents_service
        from demarly.ids import new_public_id

        orch = await agents_service.ensure_orchestrator(self.tenant_id)
        await db.execute(
            "UPDATE agents SET capabilities = $2, last_seen_at = now() WHERE tenant_id = $3 AND id = $1",
            orch["id"],
            "Routes work from the Desk to the right agent and keeps track of it.",
            self.tenant_id,
        )
        self.agents["Demarly"] = dict(orch)
        now = _now()
        shared: dict[str, dict] = {}
        for name, title, product, share, boss, caps, scope, seen in self.roster_rows:
            seen_at = now - timedelta(minutes=seen) if seen is not None else now - 3 * DAY
            link = shared.get(share) if share else None
            if link is None:
                kind, label = LINKS[product]
                link = await db.fetchrow(
                    """
                    INSERT INTO agent_links (tenant_id, public_id, kind, label, status, scopes, last_seen_at,
                                             created_by, created_at, config)
                    VALUES ($1, $2, $3, $4, 'active', $5, $6, $7, $8, $9) RETURNING *
                    """,
                    self.tenant_id,
                    new_public_id("lnk"),
                    kind,
                    label.format(name=name),
                    SCOPES[scope],
                    seen_at,
                    self.user_id,
                    now - timedelta(days=random.randint(12, 40)),
                    {"write_policy": "require_approval"},
                )
                link = dict(link)
                if share:
                    shared[share] = link
            parent = self.agents.get(boss) if boss else None
            agent = await db.fetchrow(
                """
                INSERT INTO agents (tenant_id, public_id, link_id, name, title, capabilities, reports_to, status,
                                    adapter_type, adapter_config, last_seen_at, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'mailbox', $9, $10, $11) RETURNING *
                """,
                self.tenant_id,
                new_public_id("agt"),
                link["id"],
                name,
                title,
                caps,
                parent["id"] if parent else orch["id"],
                "ready" if seen is not None else "offline",
                {"product": product},
                seen_at,
                link["created_at"],
            )
            self.links[name] = link
            self.agents[name] = dict(agent)
            await log_activity(
                self.tenant_id,
                actor_type="user",
                actor_id=self.user_id,
                action="agent.created",
                entity_type="agent",
                entity_id=agent["id"],
                details={"name": name},
            )
        await self.managed_agents()
        await self.after_roster()

    async def after_roster(self) -> None:
        from demarly import db

        # Social Listener is paused for the holidays.
        await db.execute(
            "UPDATE agents SET status = 'paused', paused_at = now() - interval '2 days' WHERE id = $1",
            self.agents["Social Listener"]["id"],
        )

    async def managed_agents(self) -> None:
        """Demarly-managed agents, created and provisioned through the real service (fake compute)."""
        from demarly import db, jobs
        from demarly.features.managed_agents import service as managed
        from demarly.features.managed_agents.schemas import Create

        now = _now()
        for name, title, boss, caps, color, model, seen in self.managed_rows:
            # Models come from the local simulator's catalogue (DEMARLY_MANAGED_AGENTS_PROVIDER=fake).
            accepted = await managed.create(
                self.principal, Create(name=name, model_id=model, color=color), key=f"demo-{name}"
            )
            await jobs.drain(timeout=30, wait_scheduled=True)
            agent_id = accepted.agent_id
            state = await db.fetchval(
                "SELECT state FROM managed_agents WHERE tenant_id = $1 AND agent_id = $2", self.tenant_id, agent_id
            )
            if state != "ready":
                raise SystemExit(f"managed agent {name} did not provision (state {state})")
            parent = self.agents[boss] if boss else self.agents["Demarly"]
            row = await db.fetchrow(
                """
                UPDATE agents SET title = $3, capabilities = $4, reports_to = $5, last_seen_at = $6,
                    created_at = $7
                WHERE tenant_id = $1 AND id = $2 RETURNING *
                """,
                self.tenant_id,
                agent_id,
                title,
                caps,
                parent["id"],
                now - timedelta(minutes=seen),
                now - timedelta(days=random.randint(8, 30)),
            )
            self.agents[name] = dict(row)
        await self.routines()

    async def routines(self) -> None:
        """Scheduled work for two of the managed agents."""
        from demarly.features.routines import service as routines
        from demarly.features.routines.schemas import RoutineCreate

        for agent, name, instructions, schedule in ROUTINES:
            await routines.create_routine(
                self.principal,
                self.agents[agent]["id"],
                RoutineCreate.model_validate(
                    {"name": name, "instructions": instructions, "schedule": schedule, "timezone": self.timezone}
                ),
            )

    # --- connectors -----------------------------------------------------------------------

    async def connectors(self) -> None:
        from demarly import db
        from demarly.features.connectors import catalog

        now = _now()
        for key, account, mode, days, used, status in self.connections:
            app = catalog.BY_KEY[key]
            meta: dict[str, Any] = {
                "name": app.name,
                "logo_url": app.logo_url,
                "account_label": account,
                "tool_mode": mode,
            }
            if used is not None:
                meta["last_used_at"] = (now - timedelta(hours=used)).isoformat()
            await db.execute(
                """
                INSERT INTO tenant_connections (tenant_id, provider, composio_connection_id, status, connected_at,
                                                metadata, created_at)
                VALUES ($1, $2, $3, $4, $5, $6, $5)
                """,
                self.tenant_id,
                key,
                f"demo_{key}",
                status,
                now - timedelta(days=days),
                meta,
            )
        for name, toolkits in self.grants.items():
            link = self.links[name]
            writes = "connectors:write" in link["scopes"]
            for key in toolkits:
                writable = writes and any(row[0] == key and row[2] == "read_write" for row in self.connections)
                await db.execute(
                    """
                    INSERT INTO link_grants (tenant_id, link_id, resource_type, resource_key, mode)
                    VALUES ($1, $2, 'connector', $3, $4) ON CONFLICT DO NOTHING
                    """,
                    self.tenant_id,
                    link["id"],
                    key,
                    "read_write" if writable else "read",
                )
        for link in self.links.values():
            await db.execute(
                """
                INSERT INTO link_grants (tenant_id, link_id, resource_type, resource_key, mode)
                VALUES ($1, $2, 'knowledge', '*', $3) ON CONFLICT DO NOTHING
                """,
                self.tenant_id,
                link["id"],
                "propose" if "kb:write" in link["scopes"] else "read",
            )

    # --- knowledge ------------------------------------------------------------------------

    async def knowledge(self) -> None:
        from .demo_kb import KB, SOURCES

        await self.load_pages(KB, SOURCES)
        await self.proposals()

    async def load_pages(self, sections, sources) -> None:
        from demarly import db
        from demarly.features.knowledge import service
        from demarly.features.knowledge.schemas import PageCreate
        from demarly.features.knowledge.settings import get_knowledge_settings
        from demarly.features.knowledge.sources import Original, create_many

        for title, body, children in sections:
            page = await service.create_page(self.tenant_id, self.user_id, PageCreate(title=title, body_md=body))
            self.pages[title] = UUID(str(page["id"]))
            for child_title, child_body in children:
                child = await service.create_page(
                    self.tenant_id,
                    self.user_id,
                    PageCreate(title=child_title, body_md=child_body, parent_id=self.pages[title]),
                )
                self.pages[child_title] = UUID(str(child["id"]))
        # Spread page edits over the last six weeks; agents wrote some of them.
        writers = [self.agents[n]["id"] for n in self.writers]
        for page_id in self.pages.values():
            when = _now() - timedelta(hours=random.randint(2, 24 * 42))
            agent = random.choice(writers) if random.random() < 0.45 else None
            await db.execute(
                """
                UPDATE kb_pages SET created_at = $3::timestamptz - interval '3 days', updated_at = $3,
                    author_type = CASE WHEN $4::uuid IS NULL THEN author_type ELSE 'agent' END,
                    author_id = coalesce($4, author_id)
                WHERE tenant_id = $1 AND id = $2
                """,
                self.tenant_id,
                page_id,
                when,
                agent,
            )
        if not sources:
            return
        await create_many(
            self.tenant_id,
            self.user_id,
            [Original(title=t, data=text.encode(), filename=f) for t, f, text in sources],
            get_knowledge_settings(),
        )

    async def proposals(self) -> None:
        from demarly import db
        from demarly.features.knowledge import proposals

        async def propose(agent: str, page: str | None, title: str | None, body: str, summary: str) -> None:
            current = None
            if page:
                current = await db.fetchrow("SELECT content_hash, body FROM kb_pages WHERE id = $1", self.pages[page])
            await proposals.create(
                self.tenant_id,
                self.links[agent]["id"],
                page=str(self.pages[page]) if page else None,
                title=title,
                body_md=(current["body"] + body) if current else body,
                summary=summary,
                base_hash=current["content_hash"] if current else None,
            )

        await propose(
            "Competitor Analyst",
            "Crewboard",
            None,
            "\n- December 2026: Crewboard Assign limited release moved to Q2 2027; add-on priced per location "
            "(source: [[Crewboard Assign announcement (summary)]]).\n",
            "Add Crewboard Assign release timing and pricing from the 3 December announcement.",
        )
        await propose(
            "Claude",
            "Support themes",
            None,
            "\n## Week of 2026-12-14\n\nQuickBooks duplicate invoices rose to 15% of tickets after the "
            "QuickBooks API change on 12 December. Linear FN-901 tracks the fix.\n",
            "Weekly theme update: QuickBooks duplicates spiked after the 12 December API change.",
        )
        await propose(
            "Claude",
            None,
            "Glossary",
            "# Glossary\n\n- **Draft day:** the morning [[Dispatch AI]] proposal.\n- **Lock:** a job "
            "[[Dispatch AI]] may not move.\n- **Window:** the arrival time promised in [[SMS reminders]].\n"
            "- **Seat:** one technician on a plan ([[Pricing and packaging]]).\n",
            "New page: a glossary of terms agents keep asking about.",
        )

    # --- desk -----------------------------------------------------------------------------

    async def desk(self) -> None:
        for scenario in SCENARIOS:
            await scenario(self)

    async def thread(self, title: str) -> UUID:
        from demarly.features.desk import service as desk

        row = await desk.create_thread(self.tenant_id, title=title, created_by=self.user_id)
        return UUID(str(row["id"]))

    async def say(self, thread_id: UUID, body: str) -> None:
        from demarly.features.desk import service as desk

        await desk.append_message(
            self.tenant_id, thread_id, kind="user", body=body, author_type="user", author_id=self.user_id
        )

    async def orch(self, thread_id: UUID, body: str) -> None:
        from demarly.features.desk import service as desk

        await desk.append_message(
            self.tenant_id,
            thread_id,
            kind="orchestrator",
            body=body,
            author_type="orchestrator",
            author_id=self.agents["Demarly"]["id"],
        )

    async def handoff(
        self,
        thread_id: UUID | None,
        agent: str,
        title: str,
        brief: str,
        *,
        steps: list[tuple[str, dict]] = (),
        end: str | None = None,
        result: str | None = None,
        citations: list[str] = (),
        question: str | None = None,
        error: str | None = None,
        cost: float | None = None,
        tokens: tuple[int, int] | None = None,
        by: str | None = None,
        then: Any = None,
    ) -> dict:
        """One handoff through its life. `by` = the agent that delegated it; `then` = an async
        callable run while it is still working (e.g. to hand sub-tasks to other agents)."""
        from demarly import db
        from demarly.features.handoffs import service as ho

        row = await ho.create_handoff(
            self.tenant_id,
            agent_id=self.agents[agent]["id"],
            title=title,
            brief=brief,
            thread_id=thread_id,
            context={"citations": list(citations)} if citations else None,
            created_by_type="agent" if by else "orchestrator",
            created_by_id=self.agents[by or "Demarly"]["id"],
        )
        hid = UUID(str(row["id"]))
        await ho.advance(self.tenant_id, hid, "working")
        for kind, data in steps:
            await ho.append_event(self.tenant_id, hid, kind, data)
        if tokens:
            await ho.append_event(self.tenant_id, hid, "usage", {"input_tokens": tokens[0], "output_tokens": tokens[1]})
        if then is not None:
            await then()
        if question:
            await ho.ask(self.tenant_id, hid, question)
        if end == "done":
            await ho.append_event(self.tenant_id, hid, "result", {"summary": result})
            await ho.finalize(self.tenant_id, hid, "done", result={"summary": result, "citations": list(citations)})
        elif end == "failed":
            await ho.finalize(self.tenant_id, hid, "failed", error=error)
        if cost is not None:
            await db.execute(
                "UPDATE handoffs SET cost_usd = $3, cost_status = 'reported', usage = $4"
                " WHERE tenant_id = $1 AND id = $2",
                self.tenant_id,
                hid,
                cost,
                {"input_tokens": tokens[0], "output_tokens": tokens[1]} if tokens else {},
            )
        return await ho.get_handoff(self.tenant_id, hid)

    async def approval(
        self,
        handoff: dict,
        agent: str,
        toolkit: str,
        tool: str,
        tool_name: str,
        arguments: dict,
        summary: str,
        status: str = "pending",
    ) -> None:
        from demarly import db
        from demarly.features.connectors import approvals

        created = await approvals.create_approval(
            self.tenant_id,
            kind="connector_write",
            title=f"{tool_name} via {agent}",
            summary=summary,
            payload={"toolkit": toolkit, "tool": tool, "tool_name": tool_name, "risk": "write", "arguments": arguments},
            link_id=self.links[agent]["id"] if agent in self.links else None,
            agent_id=self.agents[agent]["id"],
            handoff_id=UUID(str(handoff["id"])),
            ttl=timedelta(days=7),
        )
        if status != "pending":
            await db.execute(
                """
                UPDATE approvals SET status = $3, decided_by = $4, decided_at = now(),
                    result = CASE WHEN $3 = 'approved' THEN '{"ok": true}'::jsonb ELSE NULL END
                WHERE tenant_id = $1 AND id = $2
                """,
                self.tenant_id,
                UUID(created["id"]),
                status,
                self.user_id,
            )

    # --- time -----------------------------------------------------------------------------

    async def backdate(self, thread_id: UUID, start: datetime, minutes: list[float] | float = 4) -> None:
        """Lay a thread's messages out from `start`, `minutes` apart, and move its handoffs with them."""
        from demarly import db

        rows = await db.fetch(
            "SELECT id, seq, data FROM messages WHERE tenant_id = $1 AND thread_id = $2 ORDER BY seq",
            self.tenant_id,
            thread_id,
        )
        when = start
        stamps: dict[int, datetime] = {}
        for i, row in enumerate(rows):
            step = (
                minutes[i]
                if isinstance(minutes, list) and i < len(minutes)
                else (minutes if not isinstance(minutes, list) else 3)
            )
            when = when + timedelta(minutes=step) if i else when
            stamps[row["seq"]] = when
            await db.execute(
                "UPDATE messages SET created_at = $2 WHERE id = $1 AND tenant_id = $3", row["id"], when, self.tenant_id
            )
        await db.execute(
            "UPDATE threads SET created_at = $3, updated_at = $4, last_message_at = $4"
            " WHERE tenant_id = $1 AND id = $2",
            self.tenant_id,
            thread_id,
            start,
            when,
        )
        handoffs = await db.fetch(
            "SELECT * FROM handoffs WHERE tenant_id = $1 AND thread_id = $2", self.tenant_id, thread_id
        )
        for h in handoffs:
            msgs = [(r["seq"], (r["data"] or {}).get("handoff_id")) for r in rows]
            mine = [stamps[seq] for seq, ref in msgs if ref == str(h["id"])]
            created = mine[0] if mine else start
            finished = mine[-1] if len(mine) > 1 and h["finished_at"] else None
            open_ = h["finished_at"] is None
            span = (finished or (when if not open_ else _now() - timedelta(minutes=6))) - created
            events = await db.fetch("SELECT id, seq FROM handoff_events WHERE handoff_id = $1 ORDER BY seq", h["id"])
            n = max(len(events) - 1, 1)
            for e in events:
                await db.execute(
                    "UPDATE handoff_events SET created_at = $2 WHERE id = $1",
                    e["id"],
                    created + span * ((e["seq"] - 1) / n),
                )
            await db.execute(
                """
                UPDATE handoffs SET created_at = $2::timestamptz, sent_at = $2::timestamptz + interval '20 seconds',
                    accepted_at = CASE WHEN accepted_at IS NULL THEN NULL
                        ELSE $2::timestamptz + interval '1 minute' END,
                    finished_at = CASE WHEN finished_at IS NULL THEN NULL ELSE $3::timestamptz END,
                    question_at = CASE WHEN question_at IS NULL THEN NULL ELSE $2::timestamptz + $4::interval END,
                    updated_at = coalesce($3::timestamptz, $2::timestamptz + $4::interval),
                    lease_expires_at = CASE WHEN finished_at IS NULL THEN now() + interval '14 days' ELSE NULL END,
                    lease_cap_at = CASE WHEN finished_at IS NULL THEN now() + interval '14 days' ELSE NULL END
                WHERE id = $1
                """,
                h["id"],
                created,
                finished,
                span,
            )
            await db.execute(
                "UPDATE approvals SET created_at = $2::timestamptz + $3::interval * 0.8,"
                " updated_at = $2::timestamptz + $3::interval * 0.8 WHERE handoff_id = $1",
                h["id"],
                created,
                span,
            )

    async def finish(self) -> None:
        from demarly import db
        from demarly.features.handoffs import service as ho

        # Queued dispatch jobs would try to deliver these demo handoffs; nothing is listening.
        await db.execute("DELETE FROM jobs WHERE tenant_id = $1 AND kind LIKE 'handoffs.%'", self.tenant_id)
        for agent in self.agents.values():
            await ho.sync_agent_status(self.tenant_id, agent["id"])
        # Spread the activity and knowledge logs over the same six weeks, newest last.
        for table in ("activity_log", "kb_log"):
            await db.execute(
                f"""
                WITH ordered AS (
                    SELECT id, row_number() OVER (ORDER BY seq DESC) AS back FROM {table} WHERE tenant_id = $1
                )
                UPDATE {table} t SET created_at = now() - (ordered.back * interval '47 minutes')
                FROM ordered WHERE t.id = ordered.id
                """,
                self.tenant_id,
            )
        await db.execute(
            "UPDATE tenants SET name = $2, timezone = $3 WHERE id = $1", self.tenant_id, self.workspace, self.timezone
        )


# --------------------------------------------------------------------------------------------
# Desk scenarios
# --------------------------------------------------------------------------------------------


def tool(name: str, input_: dict, content: str) -> list[tuple[str, dict]]:
    return [("tool_call", {"name": name, "input": input_}), ("tool_result", {"name": name, "content": content})]


def say(text: str, progress: bool = False) -> tuple[str, dict]:
    return ("assistant", {"text": text, **({"progress": True} if progress else {})})


async def grok_team(s: Seeder, t: UUID) -> None:
    """Grok Bot hands the launch research to two of its subagents."""
    await s.handoff(
        t,
        "Researcher",
        "Dispatcher sentiment on auto-scheduling: X, Reddit, forums",
        "Find posts by dispatchers and shop owners about automatic scheduling since Nov 15. "
        "Quote phrases verbatim with links. Note objections.",
        by="Grok Bot",
        steps=[
            *tool(
                "x_search",
                {"query": "dispatcher auto schedule HVAC OR plumbing", "since": "2026-11-15"},
                "148 posts; 37 from owners or dispatchers",
            ),
            *tool(
                "reddit_search",
                {"subreddits": ["HVAC", "Plumbing", "sweatystartup"], "query": "dispatch software"},
                "61 threads; 14 relevant",
            ),
            say('Recurring phrase: "windshield time". Recurring fear: "it moved my VIP".', progress=True),
        ],
        end="done",
        result=(
            '51 relevant posts. Top themes: explanations (11 mentions of "why did it move"), VIP control '
            '(8), drive time as "windshield time" (7). 23 quotes with links are in the Drive folder '
            "*Launch research / quotes*."
        ),
        citations=["Customer interview synthesis"],
        cost=0.41,
        tokens=(121_000, 5_200),
    )
    await s.handoff(
        t,
        "Competitor Analyst",
        "How competitors pitch auto-scheduling",
        "Crewboard, Jobwise, Hearthline: landing pages, launch posts, ads. What do they promise?",
        by="Grok Bot",
        steps=[
            *tool("web_fetch", {"url": "crewboard.example.com/assign"}, "Promise: 'assign the right tech'"),
            *tool("web_fetch", {"url": "jobwise.example.com/routing"}, "Promise: 'see your route'"),
        ],
        end="done",
        result=(
            'Nobody promises explanations. Crewboard pitches "the right tech", Jobwise "see your '
            'route" (a map, no reordering). Open angle for us: *every move explained*.'
        ),
        citations=["Crewboard", "Jobwise", "Competitor landscape"],
        cost=0.19,
        tokens=(48_000, 1_900),
    )


async def launch_plan(s: Seeder) -> None:
    t = await s.thread("Dispatch AI launch: research, visuals and launch post")
    await s.say(
        t,
        "We launch Dispatch AI on January 20. I need three things: a read on how dispatchers talk "
        "about auto-scheduling online, launch visuals, and a first draft of the launch post. Use the launch "
        "plan page.",
    )
    await s.orch(
        t,
        "Splitting this three ways. Grok Bot leads the research with the Grok team, Muse takes the "
        "visuals and Claude Duet drafts the post once the research is in. All three get the "
        "Dispatch AI launch plan and Brand voice pages.",
    )
    await s.handoff(
        t,
        "Grok Bot",
        "Research: how dispatchers talk about auto-scheduling",
        "Collect how dispatchers and owners talk about automatic scheduling on X, Reddit and trade forums. "
        "Pull objections and phrases we can use. Cite knowledge pages where they agree.",
        steps=[
            say(
                "Splitting the sweep: Researcher takes X, Reddit and trade forums; Competitor Analyst checks how "
                "competitors pitch auto-scheduling. I merge."
            ),
            *tool(
                "knowledge_search",
                {"query": "dispatcher trust AI explanations"},
                "3 hits: Customer interview synthesis (SRC-02), Dispatcher survey results, Sales playbook",
            ),
            *tool(
                "x_search",
                {"query": "dispatch software auto schedule HVAC", "since": "2026-11-15"},
                "148 posts; 37 from owners or dispatchers",
            ),
            say(
                "Strongest theme: people don't mind software proposing the day, they hate not knowing why.",
                progress=True,
            ),
        ],
        end="done",
        result=(
            "**Dispatcher sentiment on auto-scheduling (148 posts, 37 from dispatchers and owners)**\n\n"
            '1. Trust comes from explanations, not accuracy: "show me why it moved Mrs. Patel" came up 11 times. '
            "Matches 73% in the dispatcher survey.\n"
            "2. Fear of losing VIP control: locks are the answer; lead with them.\n"
            '3. Drive time is the language owners use: "windshield time", "fuel".\n'
            '4. Crewboard\'s Crewboard Assign is seen as "another add-on to pay for" (Competitor Analyst).\n\n'
            "Suggested headline: *Your day, drafted by 5:30. Every move explained.*"
        ),
        citations=["Customer interview synthesis", "Dispatch AI launch plan", "Crewboard"],
        cost=0.84,
        tokens=(182_400, 9_120),
        then=lambda: grok_team(s, t),
    )
    await s.handoff(
        t,
        "Muse",
        "Launch visuals for Dispatch AI",
        "Three hero concepts for the launch page and a social card set. Calm, specific, real trades imagery. "
        "Follow Brand voice.",
        steps=[
            *tool("figma_get_file", {"file": "Brand system 2026"}, "Brand system: 4 pages, 38 components"),
            say(
                "Concept A: the 5:30 a.m. board, empty coffee cup, draft appearing. Concept B: the explanation "
                "panel close-up. Concept C: technician in a driveway, phone showing the day.",
                progress=True,
            ),
        ],
        end="done",
        result=(
            "Three concepts are in Figma under *Launch / Dispatch AI*. I recommend **B (explanation panel)** "
            "for the hero, because the research says trust comes from explanations, and **C** for social. "
            "Social card set: 6 sizes, exported to Drive."
        ),
        citations=["Brand voice", "Dispatch AI launch plan"],
        cost=1.12,
        tokens=(96_000, 14_300),
    )
    await s.handoff(
        t,
        "Claude Duet",
        "Draft the Dispatch AI launch post",
        "800 words, Brand voice, lead with explanations and locks, include the 41-minute drive-time number "
        "and one beta customer quote. Use Grok Bot's research.",
        steps=[
            *tool("knowledge_read", {"page": "Dispatch AI"}, "Dispatch AI: 4 sections, 12 records"),
            *tool("knowledge_read", {"page": "Route optimizer"}, "Route optimizer: 3 sections"),
            say('Outline done; writing section 2 of 4 ("Every move explained").', progress=True),
        ],
        tokens=(64_000, 3_100),
    )
    await s.backdate(t, _now() - timedelta(hours=5, minutes=20), [0, 1, 0.5, 2, 28, 1, 9, 7, 1, 70, 0.5])


async def kestrel_ridge(s: Seeder) -> None:
    t = await s.thread("Kestrel Ridge HVAC is at risk: save plan before the QBR")
    await s.say(
        t,
        "Kestrel Ridge renews Feb 28 and Rick mentioned Crewboard called him. Pull together "
        "everything: tickets, usage, MRR, and a save plan for the Jan 8 QBR.",
    )
    await s.orch(
        t,
        "Harbor will pull the support history and usage, Ledger the billing side. I'll ask Claude Duet "
        "to turn both into a QBR brief after.",
    )
    h = await s.handoff(
        t,
        "Harbor",
        "Kestrel Ridge HVAC: support history and usage",
        "Summarize Kestrel Ridge's tickets in the last 90 days, Dispatch AI usage trend, and the SMS incident "
        "impact. Flag anything we promised and did not do.",
        steps=[
            *tool(
                "ZENDESK_SEARCH_TICKETS",
                {"query": "organization:kestrel-ridge created>90days"},
                "23 tickets: 9 board performance, 6 reminders, 4 QuickBooks, 4 other",
            ),
            *tool("knowledge_search", {"query": "Kestrel Ridge"}, "Account: Kestrel Ridge HVAC; Call notes SRC-01"),
            say("We promised Carla a date for the board fix on Dec 10. Nobody followed up.", progress=True),
        ],
        end="done",
        result=(
            "**Kestrel Ridge, last 90 days:** 23 tickets (9 board slowness, 6 reminder questions). Dispatch AI "
            "use fell from daily to twice a week after Dec 10. **Open promise:** a date for the board "
            "performance fix, made on the Dec 10 call, never sent. Draft reply to Carla is ready; it needs "
            "your approval to send."
        ),
        citations=["Account: Kestrel Ridge HVAC", "Support themes", "Postmortem: delayed SMS reminders"],
        cost=0.37,
        tokens=(71_000, 4_400),
    )
    await s.approval(
        h,
        "Harbor",
        "zendesk",
        "ZENDESK_REPLY_TO_TICKET",
        "Reply",
        {
            "ticket_id": "48213",
            "public": True,
            "text": "Hi Carla, the board performance fix ships to your account on January 6, ahead of the "
            "January 8 review. Dev will join the call to walk through it. Sorry it took us this long "
            "to confirm. Priya",
        },
        "Public reply to Carla Nguyen (ticket 48213) confirming the January 6 board fix.",
    )
    await s.handoff(
        t,
        "Ledger",
        "Kestrel Ridge HVAC: billing and credit",
        "MRR history, invoices, and what the December SMS credit should be.",
        steps=[
            *tool("STRIPE_LIST_INVOICES", {"customer": "cus_kestrel_ridge"}, "12 invoices, all paid; Dec $4,140"),
            *tool("HUBSPOT_GET_COMPANY", {"name": "Kestrel Ridge HVAC"}, "Owner Rick Alvarado; renewal 2027-02-28"),
        ],
        question=(
            "The decision log says credit December SMS fees. For Kestrel Ridge that is $386 of SMS usage, "
            "or 10% of the December invoice ($414). Which one should I put in the plan?"
        ),
        tokens=(22_000, 900),
    )
    await s.backdate(t, _now() - timedelta(hours=2, minutes=50), [0, 1, 0.5, 26, 1, 9])


async def investor_update(s: Seeder) -> None:
    t = await s.thread("December investor update")
    await s.say(t, "Draft the December investor update from the template. Ledger has the numbers.")
    await s.orch(t, "Ledger first for the numbers, then Claude Duet drafts.")
    await s.handoff(
        t,
        "Ledger",
        "December metrics for the investor update",
        "MRR, net new MRR, logo churn, cash and runway as of Dec 15.",
        steps=[
            *tool("STRIPE_RETRIEVE_BALANCE", {}, "Available $1,284,220"),
            *tool("STRIPE_LIST_CUSTOMERS", {"status": "active"}, "214 active subscriptions"),
            *tool("GOOGLESHEETS_GET_VALUES", {"range": "Model!B4:M20"}, "Burn $142k/month"),
        ],
        end="done",
        result=(
            "**As of Dec 15:** MRR $186.4k (+$14.2k net new), logo churn 2.1%, cash $1.28M, burn $142k, "
            "runway 9 months. Kestrel Ridge is the largest at-risk account ($4.1k MRR)."
        ),
        citations=["Metrics dashboard definitions", "Churn analysis Q4 2026"],
        cost=0.21,
        tokens=(38_000, 1_800),
    )
    h = await s.handoff(
        t,
        "Claude Duet",
        "Draft the December investor update",
        "Follow the Investor update template. Be honest about the SMS incident.",
        steps=[
            *tool("knowledge_read", {"page": "Investor update template"}, "4 sections"),
            *tool(
                "NOTION_SEARCH",
                {"query": "December wins"},
                "3 pages: Tallpine expansion, trade expo talk accepted, GA date",
            ),
        ],
        end="done",
        result=(
            "Draft is below and saved to Notion. Headline: **$186k MRR, +8% month over month, Dispatch AI GA "
            "on Jan 20.** Lowlight section covers the Dec 9 SMS delay and what we changed. Ask: intros to "
            "multi-location HVAC operators. I've queued it to send to the investor list from your Gmail; "
            "approve to send."
        ),
        citations=["Investor update template", "Postmortem: delayed SMS reminders", "Decision log"],
        cost=0.66,
        tokens=(54_000, 6_900),
    )
    await s.approval(
        h,
        "Claude Duet",
        "gmail",
        "GMAIL_SEND_EMAIL",
        "Send email",
        {
            "to": ["investors@fieldnote.example.com"],
            "subject": "Fieldnote, December: $186k MRR, Dispatch AI GA Jan 20",
            "body": "Hi all,\n\nHeadline: MRR $186.4k (+8% MoM)...\n\nSam",
        },
        "Send the December investor update to the investor list (14 recipients).",
    )
    await s.backdate(t, _now() - timedelta(days=1, hours=3), [0, 1, 0.5, 18, 1, 33])


async def competitor_sweep(s: Seeder) -> None:
    t = await s.thread("Monday competitor sweep")
    await s.say(t, "@Competitor Analyst run the weekly competitor sweep.")
    await s.handoff(
        t,
        "Competitor Analyst",
        "Weekly competitor sweep",
        "Crewboard, Jobwise, Hearthline: pricing pages, launches, hiring, social. Diff against last week.",
        steps=[
            *tool("web_fetch", {"url": "crewboard.example.com/pricing"}, "No change since 2026-12-07"),
            *tool("x_search", {"query": "from:crewboard dispatch"}, "4 posts about Crewboard Assign"),
            *tool("web_fetch", {"url": "jobwise.example.com/routing"}, "New: route view (map only)"),
        ],
        end="done",
        result=(
            "**Changes this week**\n\n- **Crewboard:** Crewboard Assign limited release slipped to Q2 2027; "
            "priced per location. No route optimization. Proposed an update to the Crewboard page.\n"
            "- **Jobwise:** route view shows stops on a map, does not reorder them.\n"
            "- **Hearthline:** no changes.\n\nAngle for launch: *we reorder the route, they draw it.*"
        ),
        citations=["Crewboard", "Jobwise", "Competitor landscape"],
        cost=0.29,
        tokens=(66_000, 2_700),
    )
    await s.say(t, "Good. Make sure Claude Duet has the angle for the launch post.")
    await s.orch(t, "Done: added it to Claude Duet's launch post handoff as a follow-up.")
    await s.backdate(t, _now() - timedelta(days=2, hours=6), [0, 0.5, 52, 6, 0.5])


async def social_thread(s: Seeder) -> None:
    t = await s.thread("Social posts for the route optimizer milestone")
    await s.say(t, "We crossed 1 million optimized stops. Post Writer, draft a LinkedIn post and an X thread.")
    h = await s.handoff(
        t,
        "Post Writer",
        "1M optimized stops: LinkedIn post and X thread",
        "Brand voice: plain, specific, calm. Use the 41 minutes per technician number.",
        steps=[
            *tool("knowledge_read", {"page": "Route optimizer"}, "Saves 41 minutes per technician per day"),
            say("Draft 1 tested three hooks; going with the windshield-time framing.", progress=True),
        ],
        end="done",
        result=(
            '**LinkedIn:** "One million stops, reordered. Across 212 shops, technicians spend 41 fewer '
            "minutes a day behind the windshield. That's a fourth job, most days.\"\n\n**X thread:** 5 posts, "
            "in the approval request. Both are queued; approve to publish."
        ),
        citations=["Route optimizer", "Brand voice"],
        cost=0.12,
        tokens=(18_000, 2_200),
    )
    await s.approval(
        h,
        "Post Writer",
        "linkedin",
        "LINKEDIN_CREATE_POST",
        "Create post",
        {
            "text": "One million stops, reordered. Across 212 shops, technicians spend 41 fewer minutes a day "
            "behind the windshield. That's a fourth job, most days."
        },
        "Publish the 1M stops post on the Fieldnote company page.",
    )
    await s.backdate(t, _now() - timedelta(hours=1, minutes=40), [0, 0.5, 21])


async def offsite(s: Seeder) -> None:
    t = await s.thread("Book the April team offsite")
    await s.say(
        t,
        "OpenAI Dot, find options for a 3-day team offsite in April for 9 people. Within driving distance "
        "of Phoenix, quiet, good wifi, under $9k total.",
    )
    await s.handoff(
        t,
        "OpenAI Dot",
        "April offsite options",
        "3 days, 9 people, driving distance from Phoenix, under $9k, good wifi.",
        steps=[
            *tool(
                "GOOGLECALENDAR_FIND_FREE_SLOTS",
                {"attendees": 9, "month": "2027-04"},
                "Everyone free Apr 13-15 and Apr 20-22",
            ),
            say(
                "Shortlist: Sedona (Red Mesa Lodge), Tucson (Saguaro Wash Ranch), Flagstaff (Ponderosa Commons).",
                progress=True,
            ),
        ],
        question=(
            "Apr 13-15 or Apr 20-22? Red Mesa Lodge in Sedona is $8,640 for the 13th and $9,400 for the 20th; "
            "Saguaro Wash fits both at $7,900. Do you want me to hold Red Mesa for the 13th?"
        ),
        tokens=(12_000, 700),
    )
    await s.backdate(t, _now() - timedelta(minutes=55), [0, 0.5, 14])


async def incident(s: Seeder) -> None:
    t = await s.thread("Sentry spike on the reminders worker")
    await s.say(t, "Sentinel flagged a spike on reminders-worker. What's going on?")
    await s.handoff(
        t,
        "Sentinel",
        "Reproduce the reminders-worker error on staging",
        "Run the reminder e2e suite on staging and capture the failing request.",
        steps=[
            *tool(
                "GITHUB_LIST_PULL_REQUESTS",
                {"repo": "fieldnote-demo/api", "state": "merged", "since": "6h"},
                "2 merged: #1841 per-account SMS caps, #1843 copy fix",
            ),
            ("stderr", {"text": "Error: staging runner unreachable (ECONNREFUSED 10.0.4.12:2375)"}),
        ],
        end="failed",
        error="The staging runner is unreachable (connection refused), so the suite could not run.",
    )
    await s.orch(t, "Staging is down, so Sentinel is working from Sentry and the recent merges instead.")
    h = await s.handoff(
        t,
        "Sentinel",
        "Investigate the reminders-worker error spike",
        "Sentry shows a spike in reminders-worker. Find the cause, the blast radius and a fix.",
        steps=[
            *tool(
                "SENTRY_LIST_ISSUES",
                {"project": "reminders-worker", "since": "6h"},
                "FN-API-3F2: KeyError 'cap' in send_batch (1,204 events, 7 accounts)",
            ),
            *tool("GITHUB_GET_PULL_REQUEST", {"number": 1841}, "per-account SMS caps; merged 3h ago"),
            say("Accounts created before Nov 2025 have no cap row; #1841 assumes one exists.", progress=True),
            *tool(
                "LINEAR_CREATE_ISSUE", {"team": "ENG", "title": "Default SMS cap for legacy accounts"}, "FN-912 created"
            ),
        ],
        end="done",
        result=(
            "**Cause:** PR #1841 (per-account SMS caps) assumes every account has a cap row; 7 legacy "
            "accounts don't, so their batches fail and retry. **Impact:** reminders for those 7 accounts "
            "are delayed by about 20 minutes; nothing lost. **Fix:** default cap when the row is missing; "
            "FN-912 filed and Dev is on it. I drafted a status update for #incidents; approve to post."
        ),
        citations=["Incident response runbook", "Postmortem: delayed SMS reminders"],
        cost=0.48,
        tokens=(88_000, 3_900),
    )
    await s.approval(
        h,
        "Sentinel",
        "slack",
        "SLACK_SEND_MESSAGE",
        "Send message",
        {
            "channel": "#incidents",
            "text": "SEV3: reminders for 7 legacy accounts delayed ~20 min after #1841. "
            "Fix in FN-912, ETA 1h. No reminders lost.",
        },
        "Post a SEV3 status update in #incidents.",
        status="approved",
    )
    await s.backdate(t, _now() - timedelta(hours=7), [0, 1, 3, 1, 1, 31])


async def handled(s: Seeder) -> None:
    t = await s.thread("Weekly support themes")
    await s.say(t, "@Harbor what are this week's support themes?")
    await s.handoff(
        t,
        "Harbor",
        "Weekly support themes",
        "Top themes from Zendesk this week, with ticket counts and any spikes.",
        steps=[*tool("ZENDESK_SEARCH_TICKETS", {"query": "created>7days"}, "104 tickets")],
        end="done",
        result=(
            "104 tickets. Top: board performance (21), QuickBooks duplicates (16, spiking after the 12 Dec "
            "API change), reminder timing (12). I proposed an update to the Support themes page."
        ),
        citations=["Support themes"],
        cost=0.09,
        tokens=(24_000, 1_100),
    )
    await s.backdate(t, _now() - timedelta(days=3, hours=2), [0, 0.5, 12])

    t = await s.thread("Clean up duplicate pricing pages")
    await s.say(t, "Claude, there are two pricing pages in Notion and one in the knowledge base. Merge them.")
    await s.handoff(
        t,
        "Claude",
        "Merge duplicate pricing pages",
        "Make the knowledge base page the source of truth; archive the Notion duplicates after approval.",
        steps=[
            *tool("NOTION_SEARCH", {"query": "pricing"}, "2 pages: Pricing v3 (Oct), Pricing FINAL (Nov)"),
            *tool("knowledge_read", {"page": "Pricing and packaging"}, "3 sections"),
        ],
        end="done",
        result=(
            "The knowledge base page already matches Pricing FINAL; Pricing v3 is out of date "
            "(Pro was $69). I updated the discounting rules on the knowledge page. The Notion archive was "
            "rejected, so both Notion pages stay."
        ),
        citations=["Pricing and packaging"],
        cost=0.18,
        tokens=(31_000, 2_000),
    )
    await s.backdate(t, _now() - timedelta(days=5, hours=4), [0, 0.5, 19])


async def brand_deals(s: Seeder) -> None:
    t = await s.thread("Brand deals: trade creators for the Dispatch AI launch")
    await s.say(
        t,
        "@Mercer line up 2 or 3 trade creators to cover the Dispatch AI launch. Budget is on the brand deals "
        "page. Pitch by email or DM, whichever they answer.",
    )
    h = await s.handoff(
        t,
        "Mercer",
        "Pitch trade creators for the Dispatch AI launch",
        "Shortlist HVAC and plumbing creators whose audience is shop owners and dispatchers. Pitch 3. "
        "Max $5,000 per creator. Follow Brand voice.",
        steps=[
            *tool("knowledge_read", {"page": "Brand deals pipeline"}, "4 creators, 2 partners; Q1 budget $18,000"),
            *tool(
                "YOUTUBE_SEARCH",
                {"query": "HVAC business owner dispatch scheduling"},
                "Coil and Wrench (480k), Van Shelf Radio (65k/ep), Return Air Hour (92k)",
            ),
            *tool(
                "INSTAGRAM_SEARCH",
                {"query": "hvac dispatcher creator"},
                "@dana.dispatches (212k, 6.1% engagement), @plumb.and.level (88k)",
            ),
            say("Shortlist: Coil and Wrench (YouTube), @dana.dispatches (Instagram), Van Shelf Radio.", progress=True),
            *tool(
                "GMAIL_CREATE_EMAIL_DRAFT",
                {"to": "partnerships@coilandwrench.example.com", "subject": "Sponsoring your Feb dispatch video"},
                "Draft saved",
            ),
        ],
        end="done",
        result=(
            "**3 pitches out or queued**\n\n"
            "- **Coil and Wrench** (YouTube, 480k): emailed Marcus Hale's team, sent after your approval. "
            "They replied with a rate card; see the follow-up below.\n"
            "- **@dana.dispatches** (Instagram, 212k): DM drafted, waiting for your approval.\n"
            "- **Van Shelf Radio** (65k downloads per episode): email drafted, waiting for your approval.\n\n"
            "Toolbox Tuesdays Live declined: exclusive with Crewboard. All four are logged in HubSpot."
        ),
        citations=["Brand deals pipeline", "Dispatch AI launch plan", "Brand voice"],
        cost=0.52,
        tokens=(88_000, 6_400),
    )
    await s.approval(
        h,
        "Mercer",
        "gmail",
        "GMAIL_SEND_EMAIL",
        "Send email",
        {
            "to": ["partnerships@coilandwrench.example.com"],
            "subject": "Sponsoring your February dispatch video",
            "body": "Hi Marcus,\n\nYour video on running a 30-truck shop without a whiteboard is the one our "
            "customers send each other. On January 20 we launch Dispatch AI: it drafts the day by 5:30 a.m. and "
            "explains every move. Would you cover it in a dedicated video plus two shorts in February? Budget "
            "is in the $4-5k range.\n\nSam Keller, Fieldnote",
        },
        "Sponsorship pitch to Coil and Wrench (Marcus Hale) for a February video.",
        status="approved",
    )
    await s.approval(
        h,
        "Mercer",
        "instagram",
        "INSTAGRAM_SEND_DIRECT_MESSAGE",
        "Send direct message",
        {
            "recipient": "@dana.dispatches",
            "text": "Hi Dana, your dispatch-board reels are the most honest thing on HVAC Instagram. We launch a "
            "tool that drafts a dispatcher's day and shows why each job moved. Paid partnership, 3 reels and a "
            "story set in February? Happy to send numbers.",
        },
        "Instagram DM to @dana.dispatches pitching a paid partnership (3 reels + stories).",
    )
    await s.approval(
        h,
        "Mercer",
        "gmail",
        "GMAIL_SEND_EMAIL",
        "Send email",
        {
            "to": ["ads@vanshelfradio.example.com"],
            "subject": "Host-read ad, two February episodes",
            "body": "Hi team,\n\nWe'd like two host-read spots in February for Fieldnote Dispatch AI. Talking "
            "point: shops save 41 minutes of drive time per technician per day. What are your rates?\n\nSam",
        },
        "Ad inquiry to Van Shelf Radio for two February episodes.",
    )
    await s.handoff(
        t,
        "Mercer",
        "Coil and Wrench replied: negotiate the sponsorship",
        "Marcus's team replied with a rate card. Negotiate within budget.",
        steps=[
            *tool(
                "GMAIL_GET_THREAD",
                {"thread": "Sponsoring your February dispatch video"},
                "Reply from Jenna (Coil and Wrench): $6,500 for dedicated video + 2 shorts; $4,800 for an integration",
            ),
            *tool("HUBSPOT_UPDATE_DEAL", {"deal": "Coil and Wrench sponsorship", "stage": "Negotiating"}, "Updated"),
        ],
        question=(
            "Coil and Wrench quotes $6,500 for a dedicated video plus 2 shorts, or $4,800 for a 90-second "
            "integration. The cap is $5,000 per creator unless you approve more. Counter at $5,000 for the "
            "dedicated video, take the $4,800 integration, or approve $6,500?"
        ),
        tokens=(14_000, 800),
    )
    await s.backdate(t, _now() - timedelta(hours=26), [0, 0.5, 38, 2, 300])


async def lead_outreach(s: Seeder) -> None:
    t = await s.thread("Outbound: Phoenix and Dallas HVAC shops, 12-40 technicians")
    await s.say(
        t,
        "Relay, start the January outbound sequence to HVAC shops in Phoenix and Dallas with 12 to 40 "
        "technicians. Email first, then LinkedIn and Instagram DMs per the playbook.",
    )
    await s.orch(t, "Relay has it. Every email and DM batch comes to you for approval before it goes out.")
    h = await s.handoff(
        t,
        "Relay",
        "January outbound: Phoenix and Dallas HVAC",
        "Build the list (ICP, exclude customers), personalize step 1 emails, queue LinkedIn and Instagram DMs.",
        steps=[
            *tool("knowledge_read", {"page": "Lead outreach playbook"}, "5-step sequence; exclusions"),
            *tool("HUBSPOT_SEARCH_CONTACTS", {"query": "industry:HVAC city:(Phoenix OR Dallas)"}, "212 contacts"),
            *tool("google_maps_search", {"query": "HVAC contractor Phoenix", "min_reviews": 80}, "96 businesses"),
            say(
                "List: 64 shops after removing customers, competitors' long contracts and shops under 12 "
                "technicians. Personalizing on reviews that mention missed arrival windows.",
                progress=True,
            ),
        ],
        end="done",
        result=(
            "**64 shops, sequence started**\n\n"
            "- **Step 1 emails:** 64 personalized, sent after your approval this morning. 7 replies so far, "
            "2 demos booked (Saltbush Mechanical, Pecan Hollow Comfort).\n"
            "- **LinkedIn DMs:** 18 owners who opened but didn't reply, waiting for approval.\n"
            "- **Instagram DMs:** 9 shops active on Instagram, waiting for approval.\n\n"
            'Best subject line so far: "41 minutes a day, per technician" (58% open).'
        ),
        citations=["Lead outreach playbook", "Ideal customer profile", "Route optimizer"],
        cost=0.74,
        tokens=(140_000, 18_500),
    )
    await s.approval(
        h,
        "Relay",
        "gmail",
        "GMAIL_SEND_EMAIL",
        "Send email",
        {
            "batch": 64,
            "subject": "41 minutes a day, per technician",
            "sample_to": "owner@saltbushmech.example.com",
            "sample_body": "Hi Luis,\n\nThree of your recent Google reviews mention a technician arriving outside "
            "the window. Shops your size on Fieldnote save 41 minutes of drive time per technician a day, "
            "which is usually what fixes that. Worth 15 minutes next week?\n\nSam, Fieldnote",
        },
        "Step 1 cold emails to 64 HVAC shops in Phoenix and Dallas.",
        status="approved",
    )
    await s.approval(
        h,
        "Relay",
        "linkedin",
        "LINKEDIN_SEND_MESSAGE",
        "Send message",
        {
            "batch": 18,
            "sample_to": "Ray Okafor, Owner, Ocotillo Heating & Air",
            "sample_text": "Ray, quick one: how are you building tomorrow's schedule today, whiteboard or software?",
        },
        "LinkedIn DMs to 18 shop owners who opened the email but haven't replied.",
    )
    await s.approval(
        h,
        "Relay",
        "instagram",
        "INSTAGRAM_SEND_DIRECT_MESSAGE",
        "Send direct message",
        {
            "batch": 9,
            "sample_to": "@cedarbend_hvac",
            "sample_text": "Love the van wraps. We made a 20-second clip of how DFW shops your size plan the "
            "day in Fieldnote. Want it?",
        },
        "Instagram DMs to 9 Dallas and Phoenix shops active on Instagram.",
    )
    await s.say(t, "Nice. Who replied, and is anyone hot?")
    await s.handoff(
        t,
        "Relay",
        "Triage replies from the January outbound",
        "Sort replies, book demos for the interested ones, log everything in HubSpot.",
        steps=[
            *tool("GMAIL_FETCH_EMAILS", {"query": 'subject:"41 minutes a day" is:reply'}, "7 replies"),
            *tool(
                "GOOGLECALENDAR_CREATE_EVENT",
                {"title": "Fieldnote demo: Saltbush Mechanical", "when": "2026-12-19T10:00-07:00"},
                "Created",
            ),
            *tool("HUBSPOT_UPDATE_DEAL", {"deal": "Saltbush Mechanical", "stage": "Demo booked"}, "Updated"),
        ],
        end="done",
        result=(
            "**7 replies:** 2 demos booked (Saltbush Mechanical, Fri 10:00; Pecan Hollow Comfort, Mon 14:00), "
            '2 "after the holidays" (follow-up set for Jan 6), 1 on a Crewboard contract until 2028, '
            "2 unsubscribes. **Hot:** Saltbush (28 technicians, just lost their dispatcher)."
        ),
        citations=["Sales playbook"],
        cost=0.11,
        tokens=(26_000, 1_700),
    )
    await s.backdate(t, _now() - timedelta(hours=9), [0, 0.5, 0.5, 52, 300, 2, 14])


async def survey_analysis(s: Seeder) -> None:
    t = await s.thread("What does the dispatcher survey say about pricing?")
    await s.say(t, "@Hermes read the dispatcher survey and the pricing sheet. Is $90 for Pro + AI too high?")
    await s.handoff(
        t,
        "Hermes",
        "Dispatcher survey and pricing: is $90 too high?",
        "Read the dispatcher survey source and the pricing model sheet. Estimate willingness to pay.",
        steps=[
            *tool("knowledge_read", {"page": "Dispatcher survey results, November 2026"}, "41 responses"),
            *tool("GOOGLESHEETS_GET_VALUES", {"sheet": "Pricing model", "range": "A1:H60"}, "60 rows"),
            (
                "thinking",
                {
                    "text": "52 minutes saved a day x 21 working days at a $24/h dispatcher rate is about "
                    "$437 a month per dispatcher; at 1 dispatcher per 12 technicians the $11 AI "
                    "uplift costs $132. Value-to-price ratio about 3.3x."
                },
            ),
        ],
        end="done",
        result=(
            "**$90 holds.** The $11 AI uplift over Pro costs a 12-technician shop $132 a month; the time saved "
            "is worth about $437 a month per dispatcher (3.3x). Price sensitivity shows up only below 10 "
            "technicians, which is outside the ICP. Suggest a 60-day AI trial on annual Pro plans instead of a "
            "price cut."
        ),
        citations=["Pricing and packaging", "Ideal customer profile"],
        cost=0.27,
        tokens=(310_000, 3_400),
    )
    await s.backdate(t, _now() - timedelta(days=4, hours=1), [0, 0.5, 16])


SCENARIOS = [
    handled,
    survey_analysis,
    competitor_sweep,
    investor_update,
    brand_deals,
    incident,
    lead_outreach,
    launch_plan,
    kestrel_ridge,
    social_thread,
    offsite,
]


# --------------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------------


async def run(database: str, reset: bool, factory: type[Seeder] = Seeder) -> None:
    os.environ["JOBS_WORKER"] = "false"
    os.environ["CONNECTORS_DEMO"] = "1"
    os.environ["DEMARLY_MANAGED_AGENTS_PROVIDER"] = "fake"
    os.environ.setdefault("LOCAL_TENANT_NAME", "Fieldnote")
    os.environ.setdefault("LOCAL_OWNER_NAME", "Sam Keller")

    from demarly import db
    from demarly.config import get_settings
    from demarly.scripts.migrate import with_database

    settings = get_settings()
    url = with_database(settings.database_url, database)
    os.environ["DATABASE_URL"] = url
    get_settings.cache_clear()

    if reset:
        import asyncpg

        admin = await asyncpg.connect(with_database(url, "postgres"))
        try:
            await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        finally:
            await admin.close()

    from demarly.scripts.migrate import migrate

    await migrate(url, create=True)

    from demarly.auth import ensure_local_owner
    from demarly.main import create_app

    app = create_app(get_settings())
    async with app.router.lifespan_context(app):
        owner = await ensure_local_owner()
        existing = await db.fetchval(
            "SELECT count(*) FROM agents WHERE tenant_id = $1 AND NOT is_orchestrator", owner.tenant_id
        )
        if existing:
            raise SystemExit(f"{database} already has agents. Use --reset to rebuild it from scratch.")
        random.seed(7)
        seeder = factory(owner.tenant_id, owner.user_id, owner)
        print("agents ...", flush=True)
        await seeder.roster()
        print("connectors ...", flush=True)
        await seeder.connectors()
        print("knowledge ...", flush=True)
        await seeder.knowledge()
        print("desk ...", flush=True)
        await seeder.desk()
        await seeder.finish()
        counts = await db.fetchrow(
            """
            SELECT (SELECT count(*) FROM agents WHERE tenant_id = $1) AS agents,
                   (SELECT count(*) FROM kb_pages WHERE tenant_id = $1) AS pages,
                   (SELECT count(*) FROM tenant_connections WHERE tenant_id = $1) AS connections,
                   (SELECT count(*) FROM threads WHERE tenant_id = $1) AS threads,
                   (SELECT count(*) FROM handoffs WHERE tenant_id = $1) AS handoffs,
                   (SELECT count(*) FROM approvals WHERE tenant_id = $1 AND status = 'pending') AS approvals
            """,
            owner.tenant_id,
        )
        print("seeded " + ", ".join(f"{k}={v}" for k, v in dict(counts).items()), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database", default="demarly_demo")
    parser.add_argument("--reset", action="store_true", help="drop and recreate the database first")
    args = parser.parse_args()
    if args.database == "demarly":
        raise SystemExit("Refusing to seed the shared 'demarly' database; pick another name.")
    asyncio.run(run(args.database, args.reset))


if __name__ == "__main__":
    main()
