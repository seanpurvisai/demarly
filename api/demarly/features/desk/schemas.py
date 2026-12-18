"""Request bodies of the Desk routes. Response shapes are documented in docs/build/API-orchestration.md."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ThreadCreate(BaseModel):
    title: str = Field(default="", max_length=200)


class ThreadPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    archived: bool | None = None


class MessagePost(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
