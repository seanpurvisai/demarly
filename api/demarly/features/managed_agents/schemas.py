from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

type Model = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/+-]*$")]
type Provider = Literal["fake", "boat"]
type Color = Literal[
    "lime",
    "gold",
    "amber",
    "ochre",
    "sand",
    "copper",
    "rust",
    "terracotta",
    "coral",
    "brick",
    "crimson",
    "raspberry",
    "rose",
    "orchid",
    "plum",
    "lilac",
    "iris",
    "indigo",
    "cobalt",
    "azure",
    "sky",
    "cyan",
    "lagoon",
    "teal",
    "jade",
    "mint",
    "fern",
    "moss",
    "olive",
    "taupe",
    "slate",
    "graphite",
]
type Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00-\x1f]+$")
]
type State = Literal["provisioning", "ready", "stopping", "stopped", "starting", "deleting", "failed", "deleted"]


class Managed(BaseModel):
    provider: Provider = "fake"
    state: State
    model_id: Model
    color: Color
    operation_id: UUID | None
    error_code: str | None


class Create(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    model_id: Model
    color: Color


class Patch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    model_id: Model | None = None
    color: Color | None = None


class Accepted(BaseModel):
    agent_id: UUID
    operation_id: UUID


class Operation(Accepted):
    action: str
    state: str
    error_code: str | None
    retryable: bool
