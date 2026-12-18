from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from .schedule import Schedule

type Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00-\x1f]+$")
]
type Instructions = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]
type Timezone = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class RoutineCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    instructions: Instructions
    schedule: Schedule
    timezone: Timezone = "UTC"
    enabled: bool = True


class RoutinePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    instructions: Instructions | None = None
    schedule: Schedule | None = None
    timezone: Timezone | None = None
