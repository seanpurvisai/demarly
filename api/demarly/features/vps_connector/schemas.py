from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from demarly.features.bridge.schemas import HEARTBEAT, LEASE, MAX_FRAME, ONLINE, Label

__all__ = ["HEARTBEAT", "LEASE", "MAX_FRAME", "ONLINE"]
SCHEMA = "demarly.vps.v1"
type Harness = Literal["hermes", "mailbox"]
type Sequence = Annotated[int, Field(ge=1, le=2**53 - 1, strict=True)]
type Digest = Annotated[str, StringConstraints(pattern=r"^[a-fA-F0-9]{64}$")]


class Release(BaseModel):
    version: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")]
    amd64_sha256: Digest
    arm64_sha256: Digest


class CreateLink(BaseModel):
    label: Label
    harness: Harness
    scopes: list[str] = Field(default_factory=list, max_length=6)
    release: Release | None = None


class Redeem(BaseModel):
    code: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    harness: Harness


class Frame(BaseModel):
    schema_: Literal["demarly.vps.v1"] = Field(alias="schema")


class Hello(Frame):
    type: Literal["hello"]
    instance_id: UUID
    check_only: bool = False


class Heartbeat(Frame):
    type: Literal["heartbeat"]
    runs: list[UUID] = Field(default_factory=list, max_length=1)


class Event(Frame):
    type: Literal["event"]
    run_id: UUID
    seq: Sequence
    event: Literal[
        "run.started",
        "message.delta",
        "tool.started",
        "tool.completed",
        "tool.failed",
        "gate.requested",
        "gate.settled",
        "run.completed",
        "run.failed",
        "run.cancelled",
    ]
    data: dict


class NudgeAck(Frame):
    type: Literal["nudge_ack"]
    handoff_id: UUID
    revision: Sequence
