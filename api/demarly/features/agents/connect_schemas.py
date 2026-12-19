from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from demarly.features.vps_connector.schemas import Release

from .schemas import AuthMode, Product
from .schemas import VerifiedDelivery as VerifiedDelivery

type ConnectPhase = Literal["waiting", "authorized", "checking_tools", "testing_wake", "connected", "failed", "expired"]
type DeliveryMode = VerifiedDelivery | Literal["unverified"]


class ConnectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product: Product | Literal["grok", "bridge"]
    reconnect_agent_id: UUID | None = None
    release: Release | None = None


class TerminalCommands(BaseModel):
    add: str
    login: str
    remove: str


class ConnectAttempt(BaseModel):
    id: UUID
    link_id: UUID
    link_public_id: str
    product: Product
    auth_mode: AuthMode
    mcp_url: str
    terminal_commands: TerminalCommands | None = None
    setup_steps: str
    setup_message: str
    phase: ConnectPhase
    phase_timestamps: dict[ConnectPhase, datetime]
    created_at: datetime
    updated_at: datetime
    expires_at: datetime
    agent_id: UUID | None
    agent_public_id: str | None
    reconnect_agent_id: UUID | None
    registered_at: datetime | None
    delivery_mode: DeliveryMode
    delivery_label: str
    delivery_verified_at: datetime | None
    delivery_check_id: UUID | None
    delivery_check_expires_at: datetime | None
    error_code: str | None
    subscription_expires_at: datetime | None = None
    pairing_expires_at: datetime | None = None
    schedule_id: UUID | None = None
    schedule_interval_seconds: int | None = None
    schedule_check_in_at: datetime | None = None


class RoutineWake(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: SecretStr = Field(min_length=1, max_length=4096)
    key: SecretStr = Field(min_length=1, max_length=4096)


class DeliveryChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["checks_when_asked", "checks_on_schedule", "wakes_via_browser"]
    interval_seconds: int | None = Field(default=None, ge=300, le=604800, strict=True)


class ConfirmWakeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    correlation: UUID


class ConfirmScheduleArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent: str = Field(min_length=1, max_length=120)
    interval_seconds: Literal[600]


class ReportGrokWakeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schedule_id: UUID
    webhook: RoutineWake | None


class RegisterArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=120, pattern=r"^[^\x00-\x1f\x7f]*$")] | None
    ) = None
