from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

SCHEMA = "demarly.bridge.v1"
MAX_FRAME = 256 * 1024
HEARTBEAT = 10
LEASE = 90
ONLINE = 45

type Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
type HarnessKind = Literal["claude", "codex"]
type EventKind = Literal[
    "run.started",
    "message.delta",
    "tool.started",
    "tool.completed",
    "tool.failed",
    "clarify.requested",
    "run.completed",
    "run.failed",
    "run.cancelled",
]


class CreateLink(BaseModel):
    label: Label


class Enroll(BaseModel):
    code: Annotated[str, StringConstraints(min_length=1, max_length=128)]


class Frame(BaseModel):
    schema_: Literal["demarly.bridge.v1"] = Field(alias="schema")


class Harness(BaseModel):
    kind: HarnessKind
    version: Label


class Hello(Frame):
    type: Literal["hello"]
    instance_id: UUID
    harnesses: list[Harness] = Field(max_length=2)
    concurrency: int = Field(ge=1, le=8, strict=True)

    @model_validator(mode="after")
    def unique_harnesses(self) -> "Hello":
        if len({h.kind for h in self.harnesses}) != len(self.harnesses):
            raise ValueError("Duplicate harness.")
        return self


class Heartbeat(Frame):
    type: Literal["heartbeat"]
    runs: list[UUID] = Field(default_factory=list, max_length=8)


class Event(Frame):
    type: Literal["event"]
    run_id: UUID
    seq: int = Field(ge=1, le=2**53 - 1, strict=True)
    event: EventKind
    data: dict
