"""Process configuration for the optional hosted browser."""

import json
import os
import re
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .browser import GROK_BOT, TARGETS, Target

HOSTED_NUDGE = "Check your Demarly inbox."
_ACCOUNT_ID = re.compile(r"[0-9a-fA-F]{32}")
_DOMAIN = re.compile(r"(?:\*\.)?(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*", re.ASCII)


class MuseProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    chat_path: str = Field(pattern=r"^/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]*$", max_length=320)
    composer: str = Field(min_length=1, max_length=500)
    send: str = Field(min_length=1, max_length=500)
    signed_in: str = Field(min_length=1, max_length=500)
    signed_out: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def distinct_controls(self) -> Self:
        if len({self.composer, self.send, self.signed_in, self.signed_out}) != 4:
            raise ValueError("Muse needs distinct chat controls and sign-in markers.")
        return self

    def target(self) -> Target:
        return Target(
            name="muse",
            entry_url="https://muse.ai/",
            chat_paths=re.escape(self.chat_path),
            composer=self.composer,
            send=self.send,
            signed_in=self.signed_in,
            signed_out=self.signed_out,
            challenge=GROK_BOT.challenge,
            two_factor=GROK_BOT.two_factor,
        )


def backend() -> str:
    selected = os.getenv("DOORBELL_BACKEND", "local").strip().lower()
    if selected not in {"local", "cloudflare"}:
        raise ValueError("DOORBELL_BACKEND must be local or cloudflare.")
    return selected


def cloudflare_credentials() -> tuple[str, str]:
    account_id = os.getenv("DOORBELL_CF_ACCOUNT_ID", "").strip()
    token = os.getenv("DOORBELL_CF_API_TOKEN", "").strip()
    if not _ACCOUNT_ID.fullmatch(account_id) or not token:
        raise ValueError("Cloudflare Browser Run credentials are missing or invalid.")
    return account_id, token


def target_by_name(name: str) -> Target:
    if name == "muse" and backend() == "cloudflare":
        return MuseProfile.model_validate_json(os.getenv("DOORBELL_MUSE_TARGET", "")).target()
    return TARGETS[name]


def allowed_domains(name: str, host: str) -> list[str]:
    configured = json.loads(os.getenv("DOORBELL_CF_DOMAINS", "{}"))
    if not isinstance(configured, dict):
        raise ValueError("Cloudflare browser domains must be grouped by target.")
    extra = configured.get(name, [])
    if not isinstance(extra, list) or len(extra) > 49 or not all(
        isinstance(domain, str) and len(domain) <= 253 and _DOMAIN.fullmatch(domain) for domain in extra
    ):
        raise ValueError("Invalid Cloudflare browser domains for the selected target.")
    return list(dict.fromkeys([host, *extra]))
