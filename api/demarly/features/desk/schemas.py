"""Request bodies of the Desk routes. Response shapes are documented in docs/build/API-orchestration.md."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ThreadCreate(BaseModel):
    title: str = Field(default="", max_length=200)


class ThreadPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    archived: bool | None = None


class ReviewPost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_id: UUID
    include_brief: bool = False
    agent_id: UUID
    request_id: UUID
    text: str = Field(min_length=1, max_length=4000)


class MessagePost(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
