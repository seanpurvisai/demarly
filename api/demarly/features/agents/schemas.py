from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, StringConstraints

from demarly.core.links import SCOPES
from demarly.features.managed_agents.schemas import Managed

type LinkKind = Literal["claude", "chatgpt", "grok", "muse", "hermes", "openclaw", "bridge", "custom"]
type Product = Literal[
    "claude", "claude_code", "claude_duet", "chatgpt", "openai_dot", "codex", "grok_bot", "grok_build",
    "muse", "muse_code", "gemini", "antigravity", "cursor", "hermes", "hermes_cli", "openclaw", "opencode", "custom",
]
# Terminal clients pull from a mailbox over OAuth. The VPS product "hermes" pairs a device instead.
TERMINAL_PRODUCTS = frozenset({"claude_code", "codex", "hermes_cli"})
type AuthMode = Literal["token", "oauth"]
type WritePolicy = Literal["require_approval", "allow"]
type AdapterType = Literal["mailbox", "runs_http", "openclaw_gateway", "bridge", "boat_managed"]
type AgentStatus = Literal["ready", "working", "needs_you", "offline", "paused"]
type VerifiedDelivery = Literal["wakes_on_handoff", "checks_on_schedule", "checks_when_asked", "wakes_via_browser"]
type AgentLocation = Literal["cloud", "your_machine", "local_harness", "terminal"]
type FieldType = Literal["text", "url", "secret", "select", "number", "boolean"]
type AgentName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
type WakeKey = Annotated[str, StringConstraints(pattern=r"^[!-~]+$")]


class WakeInput(BaseModel):
    url: str
    key: WakeKey


class Wake(BaseModel):
    url: str
    has_key: bool


class LinkCreate(BaseModel):
    kind: LinkKind
    label: str
    scopes: list[str] = sorted(SCOPES - {"handoffs:delegate"})
    auth_mode: AuthMode = "token"
    write_policy: WritePolicy = "require_approval"
    wake: WakeInput | None = None


class LinkPatch(BaseModel):
    label: str | None = None
    scopes: list[str] | None = None
    status: Literal["active", "disabled"] | None = None
    write_policy: WritePolicy | None = None
    wake: WakeInput | None = None


class Link(BaseModel):
    id: UUID
    public_id: str
    kind: LinkKind
    label: str
    status: Literal["pending", "active", "disabled", "revoked"]
    scopes: list[str]
    auth_mode: AuthMode
    write_policy: WritePolicy
    wake: Wake | None
    mcp_url: str
    agent_count: int
    token_count: int
    last_seen_at: datetime | None
    last_check_in_at: datetime | None = None
    created_at: datetime


class TokenCreate(BaseModel):
    name: str
    scopes: list[str] | None = None
    ttl_days: int | None = 90


class Token(BaseModel):
    id: UUID
    link_id: UUID
    name: str
    scopes: list[str] | None
    expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


class MintedToken(BaseModel):
    token: Token
    secret: str


class Snippet(BaseModel):
    title: str
    language: str
    code: str


class LinkSetup(BaseModel):
    mcp_url: str
    instructions_text: str
    snippets: list[Snippet]


class VerifyResult(BaseModel):
    wake: Literal["sent", "none", "failed"]
    started_at: datetime
    detail: str | None = None


class Capabilities(BaseModel):
    can_wake: bool
    can_stream: bool
    can_cancel: bool
    reports_cost: bool
    keeps_session: bool
    can_ask: bool


class ConfigOption(BaseModel):
    value: str
    label: str


class ConfigField(BaseModel):
    key: str
    label: str
    type: FieldType
    required: bool
    hint: str | None = None
    options: list[ConfigOption] | None = None
    default: Any = None


class AdapterInfo(BaseModel):
    type: AdapterType
    installed: bool
    capabilities: Capabilities | None
    config_schema: list[ConfigField]


class Position(BaseModel):
    x: FiniteFloat
    y: FiniteFloat


class Positions(BaseModel):
    positions: dict[UUID, Position | None]


class AgentCreate(BaseModel):
    product: Product | None = None
    name: AgentName
    title: str = ""
    capabilities: str = ""
    link_id: UUID | None = None
    adapter_type: AdapterType
    adapter_config: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    reports_to: UUID | None = None


class AgentPatch(BaseModel):
    product: Product | None = None
    name: AgentName | None = None
    title: str | None = None
    capabilities: str | None = None
    link_id: UUID | None = None
    adapter_type: AdapterType | None = None
    adapter_config: dict[str, Any] | None = None
    secrets: dict[str, str | None] = {}
    reports_to: UUID | None = None


class AgentCard(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    public_id: str
    name: str
    title: str
    capabilities: str
    where: AgentLocation
    adapter_type: AdapterType
    managed: Managed | None = Field(None, exclude_if=lambda value: value is None)
    adapter_capabilities: Capabilities | None
    status: AgentStatus
    link_id: UUID | None
    link_status: Literal["pending", "active", "disabled", "revoked"] | None = Field(None, exclude=True)
    reports_to: UUID | None
    is_orchestrator: bool


class Agent(AgentCard):
    product: Product | Literal["demarly"]
    link_kind: LinkKind | None
    delivery_mode: VerifiedDelivery | None = None
    can_set_up_automatic_checking: bool = False
    adapter_config: dict[str, Any]
    position: Position | None
    secret_names: list[str]
    paused_at: datetime | None
    last_seen_at: datetime | None
    created_at: datetime


class OrgNode(Agent):
    reports: list["OrgNode"]


class TestCheck(BaseModel):
    name: str
    ok: bool
    detail: str


class AgentTestResult(BaseModel):
    ok: bool
    checks: list[TestCheck]
