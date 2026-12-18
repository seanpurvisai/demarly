from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, model_validator

Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240, pattern=r"^[^\x00\r\n]+$")
]
Markdown = Annotated[str, StringConstraints(max_length=500_000, pattern=r"^[^\x00]*$")]
QueryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
SearchLimit = Annotated[int, Field(ge=1, le=50)]
ProposalStatus = Literal["pending", "accepted", "rejected", "stale"]


class PageCreate(BaseModel):
    title: Title
    parent_id: UUID | None = None
    body_md: Markdown = ""


class PageUpdate(BaseModel):
    title: Title | None = None
    parent_id: UUID | None = None
    body_md: Markdown | None = None
    position: int | None = Field(default=None, ge=0, le=2_147_483_647)
    expected_hash: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_patch(self):
        for field in self.model_fields_set & {"title", "body_md", "position"}:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class PastedSource(BaseModel):
    title: Title
    text: str = Field(min_length=1)


class RecordHit(BaseModel):
    id: UUID
    citation_id: str
    page_id: UUID
    page_title: str
    heading: str | None
    text: str
    ordinal: int
    score: float
    match: Literal["keyword", "vector", "both"]
    snippet: str


class GraphNode(BaseModel):
    id: UUID
    kind: Literal["page", "source", "index"]
    title: str
    slug: str
    record_count: int
    updated_at: datetime
    parent_id: UUID | None
    degree: int


class GraphEdge(BaseModel):
    source: UUID
    target: UUID
    kind: Literal["contains", "link", "derived", "related"]
    weight: float


class KnowledgeGraph(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]
