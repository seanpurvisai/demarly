from uuid import UUID

from demarly import db
from demarly.errors import Conflict, NotFound
from demarly.events import publish
from demarly.ids import new_public_id

from . import journal, pages

_FIELDS = """
    k.id, k.kind, k.page_id, COALESCE(p.title, k.proposed_title) AS page_title,
    COALESCE(k.proposed_title, p.title) AS title, k.proposed_body AS body_md, k.base_hash,
    k.summary, k.status, k.created_at, k.decided_at,
    jsonb_build_object('type', CASE WHEN k.agent_id IS NOT NULL THEN 'agent' ELSE 'link' END,
        'id', COALESCE(k.agent_id, k.link_id), 'label', COALESCE(k.agent_name, l.label, 'Link')) AS proposed_by
    FROM kb_proposals k
    LEFT JOIN kb_pages p ON (p.tenant_id, p.id) = (k.tenant_id, k.page_id)
    LEFT JOIN agent_links l ON (l.tenant_id, l.id) = (k.tenant_id, k.link_id)
"""


async def list_proposals(tenant_id: UUID, status: str | None) -> list[dict]:
    return await db.fetch(
        f"""
        SELECT {_FIELDS} WHERE k.tenant_id = $1 AND ($2::text IS NULL OR k.status = $2)
        ORDER BY k.created_at DESC, k.id
        """,
        tenant_id,
        status,
    )


async def _get(tenant_id: UUID, proposal_id: UUID) -> dict:
    row = await db.fetchrow(f"SELECT {_FIELDS} WHERE k.tenant_id = $1 AND k.id = $2", tenant_id, proposal_id)
    if row is None:
        raise NotFound("Proposal not found.")
    return row


async def _emit(tenant_id: UUID, proposal_id: UUID) -> dict:
    proposal = await _get(tenant_id, proposal_id)
    await publish(tenant_id, "tenant", {"proposal": proposal}, event="kb.proposal")
    return proposal


async def create(
    tenant_id: UUID,
    link_id: UUID,
    *,
    page: str | None,
    title: str | None,
    body_md: str,
    summary: str,
    base_hash: str | None,
) -> dict:
    async with db.transaction():
        await pages.lock_tree(tenant_id)
        page_id = None
        if page is not None:
            page_id = await pages.resolve(tenant_id, page=page)
            row = await pages.get_row(tenant_id, page_id)
            if row["kind"] == "index":
                raise Conflict("The generated index is read-only.", code="generated_page")
            title = title or row["title"]
        proposal_id = await db.fetchval(
            """
            INSERT INTO kb_proposals (
                tenant_id, public_id, page_id, kind, proposed_title, proposed_body,
                summary, base_hash, link_id, agent_name
            )
            SELECT $1,$2,$3,$4,$5,$6,$7,$8,l.id,l.label
            FROM agent_links l WHERE l.tenant_id = $1 AND l.id = $9 RETURNING id
            """,
            tenant_id,
            new_public_id("prp"),
            page_id,
            "edit" if page_id else "create",
            title,
            body_md,
            summary,
            base_hash,
            link_id,
        )
        if proposal_id is None:
            raise NotFound("Link not found.")
        await journal.append(
            tenant_id,
            "proposal.created",
            actor_type="link",
            actor_id=link_id,
            page_id=page_id,
            proposal_id=proposal_id,
            note=summary,
        )
        return await _emit(tenant_id, proposal_id)


async def decide(tenant_id: UUID, proposal_id: UUID, *, accept: bool, actor_id: UUID) -> dict:
    desired = "accepted" if accept else "rejected"
    async with db.transaction():
        await pages.lock_tree(tenant_id)
        proposal = await _get(tenant_id, proposal_id)
        status = proposal["status"]
        if status == desired:
            return proposal
        if status == "pending":
            current = await pages.get_row(tenant_id, proposal["page_id"]) if proposal["page_id"] else None
            status = desired
            page_id = proposal["page_id"]
            if accept:
                if proposal["kind"] == "edit" and (current is None or current["content_hash"] != proposal["base_hash"]):
                    status = "stale"
                else:
                    row = await pages.save(
                        tenant_id,
                        {"title": proposal["title"], "body": proposal["body_md"]},
                        current=current,
                        actor_type=proposal["proposed_by"]["type"],
                        actor_id=UUID(proposal["proposed_by"]["id"]) if proposal["proposed_by"]["id"] else None,
                    )
                    page_id = row["id"]
            await db.execute(
                """
                UPDATE kb_proposals SET status = $3, decided_by = $4, decided_at = now(), page_id = $5
                WHERE tenant_id = $1 AND id = $2
                """,
                tenant_id,
                proposal_id,
                status,
                actor_id,
                page_id,
            )
            await journal.append(
                tenant_id,
                f"proposal.{status}",
                actor_type="user",
                actor_id=actor_id,
                page_id=page_id,
                proposal_id=proposal_id,
                note=proposal["summary"],
            )
            proposal = await _emit(tenant_id, proposal_id)
        elif status != "stale" or not accept:
            raise Conflict("This proposal has already been decided.", code="proposal_decided")
    if status == "stale":
        raise Conflict("The page changed after this proposal was created.", code="stale_proposal")
    return proposal
