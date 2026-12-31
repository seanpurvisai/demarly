"""Recurring sweep: expire overdue approvals and close requests for apps already connected."""

from __future__ import annotations

from demarly.jobs import recurring

from . import approvals


@recurring("connectors.expire_approvals", every=300)
async def expire_approvals() -> None:
    await approvals.expire_overdue(None)
    await approvals.resolve_connected_requests(None)
