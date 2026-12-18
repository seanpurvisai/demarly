"""Recurring sweep: pending approvals past their expiry become `expired`."""

from __future__ import annotations

from demarly.jobs import recurring

from . import approvals


@recurring("connectors.expire_approvals", every=300)
async def expire_approvals() -> None:
    await approvals.expire_overdue(None)
