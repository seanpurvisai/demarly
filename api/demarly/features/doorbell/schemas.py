from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class DoorbellStatus(BaseModel):
    status: Literal["disconnected", "saved", "needs_attention"]
    fallback: Literal["inbox_check"] = "inbox_check"
    has_screenshot: bool = False
    target: str | None = None
    reason: str | None = None
    hosted_target: str | None = None
    enabled: bool | None = None


class DoorbellSignIn(BaseModel):
    id: UUID
    live_view_url: str
    expires_at: datetime
