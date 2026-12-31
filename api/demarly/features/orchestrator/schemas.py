from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

Mode = Literal["rules", "model"]
Source = Literal["env", "workspace", "none"]
Action = Literal["delegate", "answer", "clarify"]
Reason = Literal["mention", "follow_up", "single_agent", "command", "model", "keyword", "fallback"]


class Candidate(BaseModel):
    agent_id: str
    name: str
    score: float | None = None


class Decision(BaseModel):
    action: Action
    agent_id: str | None = None
    agent_name: str | None = None
    agent_ids: list[str] = Field(default_factory=list)
    suggest_all_agents: bool = False
    brief: str
    confidence: float
    reason: Reason
    candidates: list[Candidate] = Field(default_factory=list)
    # A clarify decision whose candidates are open handoffs the reply can be delivered to.
    reply: bool = False


class ModelInfo(BaseModel):
    base_url: str
    model: str
    has_key: bool


class SettingsView(BaseModel):
    mode: Mode
    model: ModelInfo | None
    confidence_threshold: float
    source: Source


class SettingsUpdate(BaseModel):
    mode: Mode
    base_url: str | None = Field(None, max_length=2048)
    model: str | None = Field(None, max_length=200)
    api_key: SecretStr | None = Field(None, max_length=4096)
    confidence_threshold: float | None = Field(None, ge=0, le=1)


class RouterTest(BaseModel):
    message: str = Field(min_length=1, max_length=20_000)
    thread_id: UUID | None = None

    @field_validator("message")
    @classmethod
    def clean(cls, value: str) -> str:
        cleaned = value.replace("\x00", "").strip()
        if not cleaned:
            raise ValueError("The message is empty.")
        return cleaned


class RouterTestResult(BaseModel):
    decision: Decision
    latency_ms: int
    used_model: bool


class ChoiceRequest(BaseModel):
    agent_id: UUID | Literal["all"]


class ModelDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action: Action
    agent: str | None = Field(max_length=200)
    brief: str = Field(max_length=20_000)
    kb_queries: list[str] = Field(max_length=3)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
