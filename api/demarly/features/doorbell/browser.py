"""Browser provider contract and per-site UI definitions."""

import re
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

type Reason = Literal[
    "blocked", "sign_in", "two_factor", "chat_changed", "ui_changed", "timeout", "browser_error", "unconfirmed"
]


@dataclass(frozen=True)
class Target:
    name: str
    entry_url: str
    chat_paths: str
    composer: str
    send: str
    signed_in: str
    signed_out: str
    challenge: str
    two_factor: str

    def is_chat(self, url: str) -> bool:
        chat, entry = urlsplit(url), urlsplit(self.entry_url)
        return (
            (chat.scheme, chat.netloc) == (entry.scheme, entry.netloc)
            and not chat.query
            and not chat.fragment
            and re.fullmatch(self.chat_paths, chat.path) is not None
        )


GROK_BOT = Target(
    name="grok_bot",
    entry_url="https://cursor.com/bot/onboarding",
    chat_paths=r"/bot/(?!onboarding(?:/|$)|settings(?:/|$))[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*/?",
    composer='[contenteditable="true"][role="textbox"], textarea',
    send='button[aria-label="Send"], button[aria-label="Send message"], button[title="Send"]',
    signed_in='[contenteditable="true"][role="textbox"], textarea',
    signed_out='a:has-text("Sign in"), button:has-text("Sign in"), input[type="password"]',
    challenge='iframe[src*="captcha"], iframe[src*="challenges.cloudflare.com"], #challenge-running, #challenge-form',
    two_factor='input[autocomplete="one-time-code"]',
)

TARGETS = {GROK_BOT.name: GROK_BOT}


@dataclass(frozen=True)
class BrowserSession:
    chat_url: str = field(repr=False)
    state: dict[str, Any] = field(repr=False)


@dataclass(frozen=True)
class BrowserResult:
    outcome: Literal["submitted", "needs_attention", "uncertain"]
    reason: Reason | None = None
    screenshot: bytes | None = field(default=None, repr=False)
    refreshed_session: BrowserSession | None = field(default=None, repr=False)


class DoorbellBrowser(Protocol):
    async def ring(self, target: Target, session: BrowserSession, handoff_id: str | None) -> BrowserResult: ...


def nudge_text(handoff_id: str | None = None) -> str:
    text = "You have new work in Demarly. Check your Demarly inbox and handle it."
    if handoff_id is None:
        return text
    if not re.fullmatch(r"ho_[23456789abcdefghjkmnpqrstuvwxyz]{12}", handoff_id):
        raise ValueError("Expected a Demarly handoff ID.")
    return f"{text} Handoff {handoff_id}."
