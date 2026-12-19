from dataclasses import dataclass
from typing import Any
from uuid import UUID

from demarly import db
from demarly.core import services

AGENT_CARDS = "demarly.features.agents.service.list_agent_cards"


@dataclass(frozen=True)
class Card:
    agent_id: str
    name: str
    title: str
    capabilities: str
    where: str
    status: str
    adapter_type: str
    adapter_capabilities: dict[str, Any] | None = None
    link_status: str | None = None

    @property
    def routable(self) -> bool:
        return self.status in {"ready", "working", "needs_you"}

    @property
    def broadcast_eligible(self) -> bool:
        if self.adapter_type == "boat_managed":
            return self.routable
        return self.link_status == "active" and self.status != "paused"

    @property
    def location(self) -> str:
        return {
            "cloud": "in the cloud",
            "your_machine": "on your machine",
            "local_harness": "on the local harness",
            "terminal": "in your terminal",
        }.get(self.where, f"on {self.where}")

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "Card":
        return cls(
            agent_id=str(row.get("id") or row["name"]),
            name=row["name"],
            title=row["title"],
            capabilities=row["capabilities"],
            where=row["where"],
            status=row["status"],
            adapter_type=row["adapter_type"],
            adapter_capabilities=row.get("adapter_capabilities"),
            link_status=row.get("link_status"),
        )


async def load_cards(tenant_id: UUID) -> list[Card]:
    # The agents service lazily creates the orchestrator. An empty roster needs no provisioning.
    if not await db.fetchval("SELECT 1 FROM agents WHERE tenant_id = $1 AND NOT is_orchestrator LIMIT 1", tenant_id):
        return []
    rows = await services.call(AGENT_CARDS, tenant_id)
    return [
        Card.from_row({**row.model_dump(), "link_status": row.link_status})
        for row in rows
        if not row.is_orchestrator
    ]
