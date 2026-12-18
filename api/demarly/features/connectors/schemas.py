"""Request bodies for the connectors REST routes (API-wave1 §3). Responses are plain dicts built in
`service.connection_out`, `service.grant_out` and `approvals.approval_out`."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class ConnectBody(BaseModel):
    toolkit: str = Field(min_length=1, max_length=100)
    return_url: str = Field(min_length=1, max_length=2000)


class ToolModeBody(BaseModel):
    mode: Literal["read", "read_write", "custom"]
    tools: list[str] | None = None


class GrantBody(BaseModel):
    link_id: UUID
    resource_type: Literal["connector", "knowledge"]
    resource_key: str = Field(min_length=1, max_length=100)
    mode: Literal["none", "read", "read_write", "custom", "propose"]
    tools: list[str] | None = None
