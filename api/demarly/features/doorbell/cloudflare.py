"""Cloudflare Browser Run lifecycle and owner-only Live View."""

import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx
from playwright.async_api import Browser, Error, Page, async_playwright, expect

from . import config
from .browser import BrowserResult, BrowserSession, Target
from .local import PlaywrightBrowser, capture_session, load_chat

SETUP_SECONDS = 300
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}", re.ASCII)


class BrowserRunError(RuntimeError):
    """Sanitized provider failure. Provider bodies and URLs may contain credentials."""


class ChatNotReady(ValueError):
    """The owner can correct the current page and try saving again."""


@dataclass(frozen=True)
class LiveSetup:
    browser_id: str = field(repr=False)
    tab_id: str = field(repr=False)
    url: str = field(repr=False)


def _provider_id(value: Any) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise BrowserRunError("Browser Run returned an invalid session or tab ID.")
    return value


def _live_view_url(value: Any) -> str:
    if not isinstance(value, str):
        raise BrowserRunError("Browser Run did not provide a Live View URL.")
    try:
        url = urlsplit(value)
    except ValueError:
        raise BrowserRunError("Browser Run returned an invalid Live View URL.") from None
    if url.scheme != "https" or url.netloc != "live.browser.run" or not url.path.startswith("/ui/"):
        raise BrowserRunError("Browser Run returned an invalid Live View URL.")
    return value


class CloudflareBrowser(PlaywrightBrowser):
    capture_failures = False

    def __init__(self) -> None:
        account_id, token = config.cloudflare_credentials()
        self._path = f"api.cloudflare.com/client/v4/accounts/{account_id}/browser-run/devtools/browser"
        self._headers = {"Authorization": f"Bearer {token}"}

    def message(self, handoff_id: str | None) -> str:
        return config.HOSTED_NUDGE

    async def _request(self, method: str, suffix: str = "", **kwargs: Any) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(headers=self._headers, timeout=6, trust_env=False) as client:
                response = await client.request(method, f"https://{self._path}{suffix}", **kwargs)
            if method == "DELETE" and (response.is_success or response.status_code in (404, 410)):
                return {}
            response.raise_for_status()
            payload = response.json()
            if isinstance(payload, dict):
                return payload
        except (httpx.HTTPError, ValueError):
            pass
        raise BrowserRunError("Browser Run did not complete the requested operation.")

    async def _create(self, target: Target, keep_alive: int) -> str:
        entry = urlsplit(target.entry_url)
        if entry.scheme != "https" or not entry.hostname:
            raise ValueError("Hosted doorbells require an HTTPS target.")
        payload = await self._request(
            "POST",
            params={"keep_alive": keep_alive, "recording": "false"},
            json={"guardrails": {"allowedDomains": config.allowed_domains(target.name, entry.hostname)}},
        )
        return _provider_id(payload.get("sessionId"))

    async def close(self, browser_id: str) -> None:
        await self._request("DELETE", f"/{_provider_id(browser_id)}")

    async def close_quietly(self, browser_id: str) -> None:
        try:
            await self.close(browser_id)
        except BrowserRunError:
            pass  # The provider's short inactivity timeout is the fallback.

    @asynccontextmanager
    async def _connect(self, browser_id: str) -> AsyncIterator[Browser]:
        async with async_playwright() as playwright:
            yield await playwright.chromium.connect_over_cdp(
                f"wss://{self._path}/{_provider_id(browser_id)}",
                headers=self._headers,
                timeout=6_000,
            )

    async def start_sign_in(self, target: Target) -> LiveSetup:
        browser_id = await self._create(target, SETUP_SECONDS * 1000)
        try:
            tab = await self._request("PUT", f"/{browser_id}/json/new", params={"url": target.entry_url})
            tab_id = _provider_id(tab.get("id"))
            view = await self._request(
                "POST", f"/{browser_id}/live_view",
                json={"mode": "tab", "targetId": tab_id, "expiresInMs": SETUP_SECONDS * 1000},
            )
            return LiveSetup(browser_id, tab_id, _live_view_url(view.get("devtoolsFrontendUrl")))
        except BaseException:
            await self.close_quietly(browser_id)
            raise

    async def capture(self, target: Target, browser_id: str, tab_id: str) -> BrowserSession:
        try:
            async with asyncio.timeout(12), self._connect(browser_id) as browser:
                for context in browser.contexts:
                    for page in context.pages:
                        if not target.is_chat(page.url):
                            continue
                        cdp = await context.new_cdp_session(page)
                        info = await cdp.send("Target.getTargetInfo")
                        if info["targetInfo"]["targetId"] == tab_id:
                            state = await capture_session(page, target)
                            if state.state["cookies"]:
                                return state
                            raise ChatNotReady("The selected chat did not provide reusable first-party cookies.")
        except Error:
            raise BrowserRunError("The sign-in browser is unavailable. Start sign-in again.") from None
        except TimeoutError:
            raise BrowserRunError("The sign-in browser took too long. Try saving again.") from None
        except ValueError as exc:
            raise ChatNotReady(str(exc)) from None
        raise ChatNotReady("Open the intended signed-in chat in the original browser tab before saving.")

    @asynccontextmanager
    async def open_ring_page(self, target: Target, session: BrowserSession) -> AsyncIterator[Page]:
        browser_id = await self._create(target, 15_000)
        try:
            async with self._connect(browser_id) as browser:
                context = await browser.new_context(
                    storage_state=session.state, accept_downloads=False, service_workers="block",
                )
                page = await context.new_page()
                page.set_default_timeout(4_000)
                yield page
        finally:
            await self.close_quietly(browser_id)

    async def verify(self, target: Target, session: BrowserSession) -> BrowserSession:
        if not target.is_chat(session.chat_url):
            raise ChatNotReady("Open the intended signed-in chat before saving.")
        try:
            async with asyncio.timeout(27), self.open_ring_page(target, session) as page:
                if await load_chat(page, target, session.chat_url):
                    raise ChatNotReady("A fresh browser could not open the selected signed-in chat.")
                await expect(page.locator(target.composer).filter(visible=True)).to_be_empty(timeout=1_000)
                if await page.locator(target.send).filter(visible=True).count() != 1:
                    raise ChatNotReady("The selected chat's Send control could not be confirmed.")
                verified = await capture_session(page, target)
                if not verified.state["cookies"]:
                    raise ChatNotReady("The selected chat did not retain reusable first-party cookies.")
                return verified
        except ChatNotReady:
            raise
        except (Error, ValueError, TimeoutError, AssertionError):
            raise ChatNotReady("A fresh browser could not verify the selected chat and its empty composer.") from None

    async def ring(self, target: Target, session: BrowserSession, handoff_id: str | None) -> BrowserResult:
        try:
            return await super().ring(target, session, handoff_id)
        except (BrowserRunError, ValueError):
            return BrowserResult("needs_attention", "browser_error")
