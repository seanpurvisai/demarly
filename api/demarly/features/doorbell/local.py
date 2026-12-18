"""Playwright transport. Every operation gets an isolated, temporary Chromium context."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import Error, Locator, Page, async_playwright, expect

from .browser import BrowserResult, BrowserSession, Reason, Target, nudge_text

_BROWSER_DIR = Path(__file__).resolve().parents[3] / ".venv" / "doorbell-browsers"


def _api_chromium(default_path: str) -> str | None:
    executable = Path(default_path)
    local = _BROWSER_DIR / executable.parent.parent.name / executable.parent.name / executable.name
    return str(local) if not executable.is_file() and local.is_file() else None


@asynccontextmanager
async def open_page(*, headed: bool = False, session: BrowserSession | None = None) -> AsyncIterator[Page]:
    async with async_playwright() as playwright:
        # The spike's Chromium is installed in this API environment.
        browser = await playwright.chromium.launch(
            headless=not headed,
            executable_path=_api_chromium(playwright.chromium.executable_path),
            timeout=8_000,
        )
        try:
            context = await browser.new_context(
                storage_state=session.state if session else None,
                accept_downloads=False,
                service_workers="block" if not headed else "allow",
            )
            page = await context.new_page()
            page.set_default_timeout(4_000)
            yield page
        finally:
            await browser.close()


def _visible(page: Page, selectors: str) -> Locator:
    return page.locator(selectors).filter(visible=True)


async def _attention(page: Page, target: Target) -> Reason | None:
    if await _visible(page, target.challenge).count():
        return "blocked"
    if await _visible(page, target.two_factor).count():
        return "two_factor"
    if await _visible(page, target.signed_out).count():
        return "sign_in"
    return None


async def load_chat(page: Page, target: Target, chat_url: str) -> Reason | None:
    response = await page.goto(chat_url, wait_until="domcontentloaded", timeout=12_000)
    if response and response.status in (403, 429):
        return "blocked"
    if response and response.status == 401:
        return "sign_in"
    await _visible(
        page, f"{target.signed_in}, {target.signed_out}, {target.challenge}, {target.two_factor}"
    ).first.wait_for()
    reason = await _attention(page, target)
    if reason or page.url != chat_url:
        return reason or "chat_changed"
    if await _visible(page, target.signed_in).count() != 1 or await _visible(page, target.composer).count() != 1:
        return "ui_changed"
    return None


async def capture_session(page: Page, target: Target) -> BrowserSession:
    chat_url = page.url
    if not target.is_chat(chat_url) or await _attention(page, target):
        raise ValueError("Open the intended signed-in agent chat before saving.")
    if await _visible(page, target.signed_in).count() != 1 or await _visible(page, target.composer).count() != 1:
        raise ValueError("The selected chat's signed-in composer could not be confirmed.")
    cookies = await page.context.cookies()
    if page.url != chat_url:
        raise ValueError("The chat changed while saving the session.")
    selected = urlsplit(chat_url)
    host = selected.hostname
    assert host is not None
    # Keep first-party cookies only. App storage can also cache conversation data.
    cookies = [
        cookie
        for cookie in cookies
        if host == cookie["domain"].lstrip(".") or host.endswith("." + cookie["domain"].lstrip("."))
    ]
    return BrowserSession(chat_url, {"cookies": cookies, "origins": []})


class PlaywrightBrowser:
    capture_failures = True

    def open_ring_page(self, target: Target, session: BrowserSession) -> AbstractAsyncContextManager[Page]:
        return open_page(session=session)

    def message(self, handoff_id: str | None) -> str:
        return nudge_text(handoff_id)

    async def _failure(self, page: Page, reason: Reason, *, clicked: bool = False) -> BrowserResult:
        screenshot = None
        if self.capture_failures:
            try:
                screenshot = await page.screenshot(
                    timeout=4_000,
                    mask=[page.locator('input, textarea, [contenteditable="true"]')],
                )
            except Error:
                pass  # A crashed/closed browser may have no page to capture.
        return BrowserResult("uncertain" if clicked else "needs_attention", reason, screenshot)

    async def ring(self, target: Target, session: BrowserSession, handoff_id: str | None) -> BrowserResult:
        text = self.message(handoff_id)
        if not target.is_chat(session.chat_url):
            return BrowserResult("needs_attention", "chat_changed")
        clicked = False
        try:
            async with self.open_ring_page(target, session) as page:
                try:
                    async with asyncio.timeout(20):
                        reason = await load_chat(page, target, session.chat_url)
                        if reason:
                            return await self._failure(page, reason)
                        composer = _visible(page, target.composer)
                        await expect(composer).to_be_empty(timeout=1_000)
                        reason = await _attention(page, target)
                        if reason or page.url != session.chat_url:
                            return await self._failure(page, reason or "chat_changed")
                        await composer.fill(text)
                        send = _visible(page, target.send)
                        await expect(send).to_be_enabled(timeout=3_000)
                        reason = await _attention(page, target)
                        if reason or page.url != session.chat_url:
                            return await self._failure(page, reason or "chat_changed")
                        clicked = True  # A click may submit even when its acknowledgment times out.
                        await send.click()
                        await expect(composer).to_be_empty(timeout=3_000)
                        reason = await _attention(page, target)
                        if reason or page.url != session.chat_url:
                            return await self._failure(page, reason or "chat_changed", clicked=True)
                        try:
                            # Save a refreshed cookie after a confirmed send when the site rotates it.
                            async with asyncio.timeout(1):
                                refreshed = await capture_session(page, target)
                        except (Error, ValueError, TimeoutError):
                            refreshed = None
                        return BrowserResult("submitted", refreshed_session=refreshed)
                except (AssertionError, Error, TimeoutError) as exc:
                    reason = await _attention(page, target) if not page.is_closed() else None
                    if clicked:
                        return await self._failure(page, reason or "unconfirmed", clicked=True)
                    if isinstance(exc, TimeoutError):
                        reason = reason or "timeout"
                    return await self._failure(page, reason or "ui_changed")
        except Error:
            return BrowserResult("uncertain" if clicked else "needs_attention", "browser_error")
