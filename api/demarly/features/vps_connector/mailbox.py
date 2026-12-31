from uuid import UUID

from demarly import db
from demarly.features.bridge.runs import frame

from .schemas import NudgeAck
from .service import Device

_PENDING = """
    SELECT h.id, h.public_id, pending.revision
    FROM handoffs h
    JOIN agents a ON a.tenant_id = h.tenant_id AND a.id = h.agent_id AND a.link_id = h.link_id
    LEFT JOIN vps_nudges n ON n.tenant_id = h.tenant_id AND n.link_id = h.link_id AND n.handoff_id = h.id
    -- A claimed write is visible to the agent but must not wake it, even if it has
    -- not read a follow-up that the device already acknowledged.
    JOIN LATERAL (
        SELECT max(e.seq) AS revision, max(e.seq) FILTER (WHERE e.kind = 'approval') AS approval_seq
        FROM handoff_events e
        WHERE e.tenant_id = h.tenant_id AND e.handoff_id = h.id AND e.seq > coalesce(n.revision, 0)
          AND NOT (e.kind = 'approval' AND e.data @> '{"kind":"connector_write","status":"approved"}'::jsonb)
    ) pending ON pending.revision IS NOT NULL
    WHERE h.tenant_id = $1 AND h.link_id = $2 AND h.agent_id = $3 AND a.adapter_type = 'mailbox'
      AND a.paused_at IS NULL AND a.status <> 'paused'
      AND h.last_event_seq > coalesce(n.revision, 0)
      AND h.state IN ('sent', 'accepted', 'working', 'needs_input', 'stop_requested')
      AND (h.state IN ('sent', 'stop_requested') OR h.follow_ups_pending > 0
           OR (h.answer IS NOT NULL AND h.answer_delivered_at IS NULL)
           OR h.last_approval_read_seq < pending.approval_seq)
"""


async def poll(device: Device, agent_id: UUID, agent: str, link: str) -> list[dict]:
    rows = await db.fetch(_PENDING + " ORDER BY h.created_at LIMIT 20", device.tenant_id, device.link_id, agent_id)
    return [
        frame(
            "nudge",
            handoff_id=str(row["id"]),
            revision=row["revision"],
            wake={
                "schema": "demarly.wake.v1",
                "kind": "inbox_updated",
                "agent": agent,
                "link": link,
                "handoff": row["public_id"],
                "correlation": f"{row['public_id']}:{row['revision']}",
            },
        )
        for row in rows
    ]


async def acknowledge(device: Device, agent_id: UUID, incoming: NudgeAck) -> None:
    await db.execute(
        """
        INSERT INTO vps_nudges (tenant_id, link_id, handoff_id, revision)
        SELECT tenant_id, link_id, id, $5 FROM handoffs
        WHERE tenant_id = $1 AND link_id = $2 AND agent_id = $3 AND id = $4 AND last_event_seq >= $5
        ON CONFLICT (tenant_id, link_id, handoff_id) DO UPDATE
        SET revision = greatest(vps_nudges.revision, EXCLUDED.revision)
        """,
        device.tenant_id,
        device.link_id,
        agent_id,
        incoming.handoff_id,
        incoming.revision,
    )
