from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

type ComputerState = Literal["unavailable", "stopped", "booting", "running", "error"]
type Policy = Literal["view", "control"]


class ControlInfo(BaseModel):
    holder: Literal["none", "you", "someone_else"]
    # Only the holder learns the lease: the web view renews and hands back with it.
    lease_id: UUID | None = None
    expires_at: datetime | None = None


class ComputerStatus(BaseModel):
    agent_id: UUID
    provider: Literal["fake", "boat"] | None
    state: ComputerState
    vm_state: str
    screen_available: bool
    screen_width: int
    screen_height: int
    control: ControlInfo
    agent_working: bool
    can_take_control: bool
    error_code: str | None
    message: str
    last_screenshot_at: datetime | None


class LiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy: Policy = "view"


class LiveView(BaseModel):
    # Relative to the API base (e.g. "/computer-screen/<capability>/"). Never a provider URL.
    path: str
    policy: Policy
    expires_at: datetime


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Reconnect revokes every open live view (old capabilities stop working) and starts fresh.
    reconnect: bool = False


class RenewControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lease_id: UUID
