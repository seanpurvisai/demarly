"""Request bodies of the handoff routes. Response shapes are plain dicts built by `service.to_public`
and documented as TypeScript types in docs/build/API-orchestration.md."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field


class HandoffCreate(BaseModel):
    agent_id: UUID
    title: str = Field(min_length=1, max_length=200)
    brief: str = Field(default="", max_length=40_000)
    thread_id: UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=200)


class TextBody(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
