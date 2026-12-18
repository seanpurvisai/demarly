"""Tenant-scoped session vault, failure state and one-shot handoff delivery."""

import asyncio
import json
from base64 import b64decode, b64encode
from dataclasses import dataclass
from uuid import UUID

from demarly import db, secrets
from demarly.errors import Conflict, NotFound

from . import config
from .browser import BrowserResult, BrowserSession, DoorbellBrowser, Target

_REASONS = {
    "blocked": "The site blocked the browser or presented a challenge.",
    "sign_in": "Sign in again in the Demarly browser.",
    "two_factor": "Complete two-factor authentication in the Demarly browser.",
    "chat_changed": "Open and save the intended chat again.",
    "ui_changed": "The chat controls changed or are unavailable.",
    "timeout": "The browser took too long to respond.",
    "browser_error": "The browser or saved session is unavailable.",
    "unconfirmed": "The message submission could not be confirmed.",
}


@dataclass(frozen=True)
class RingResult:
    outcome: str
    reason: str | None = None

    @property
    def detail(self) -> str:
        if self.outcome == "submitted":
            return "The browser submitted the inbox nudge. Waiting for the agent to check its Demarly inbox."
        message = _REASONS.get(self.reason or "", "Connect the doorbell browser.")
        return f"Browser doorbell needs your attention. {message} The handoff is available for the next inbox check."


def _encrypt_session(session: BrowserSession) -> str:
    return secrets.encrypt(json.dumps({"chat_url": session.chat_url, "state": session.state}))


async def owner_agent(tenant_id: UUID, public_id: str) -> dict:
    row = await db.fetchrow(
        """
        SELECT a.id, a.link_id, l.kind::text AS link_kind, l.status::text AS link_status,
               (a.adapter_config->>'wake' = 'doorbell') IS TRUE AS enabled
        FROM agents a LEFT JOIN agent_links l ON l.tenant_id = a.tenant_id AND l.id = a.link_id
        WHERE a.tenant_id = $1 AND a.public_id = $2 AND a.adapter_type = 'mailbox'
        """,
        tenant_id,
        public_id,
    )
    if row is None:
        raise NotFound("Mailbox agent not found.")
    return row


async def session_status(tenant_id: UUID, agent_id: UUID) -> dict | None:
    return await db.fetchrow(
        """
        SELECT d.target, d.revision, d.attention, d.screenshot_ciphertext IS NOT NULL AS has_screenshot
        FROM doorbell_sessions d JOIN agents a
          ON a.tenant_id = d.tenant_id AND a.id = d.agent_id AND a.link_id = d.link_id
        WHERE d.tenant_id = $1 AND d.agent_id = $2
        """,
        tenant_id,
        agent_id,
    )


async def save_session(
    tenant_id: UUID,
    agent_id: UUID,
    link_id: UUID,
    target: Target,
    session: BrowserSession,
    *,
    expected_revision: UUID | None,
) -> None:
    if not target.is_chat(session.chat_url):
        raise ValueError("Expected a chat URL for the selected target.")
    ciphertext = _encrypt_session(session)
    async with db.transaction():
        link = await db.fetchrow(
            """
            SELECT l.id FROM agents a JOIN agent_links l ON l.tenant_id = a.tenant_id AND l.id = a.link_id
            WHERE a.tenant_id = $1 AND a.id = $2 AND a.adapter_type = 'mailbox'
              AND l.id = $3 AND l.status IN ('pending', 'active')
            FOR UPDATE OF a
            """,
            tenant_id,
            agent_id,
            link_id,
        )
        if link is None:
            raise NotFound("Mailbox agent or active link not found.")
        current = await db.fetchrow(
            "SELECT link_id, revision FROM doorbell_sessions WHERE tenant_id = $1 AND agent_id = $2 FOR UPDATE",
            tenant_id,
            agent_id,
        )
        revision = current["revision"] if current and current["link_id"] == link_id else None
        if revision != expected_revision:
            raise Conflict("The browser session changed. Start sign-in again.")
        await db.execute(
            """
            INSERT INTO doorbell_sessions (tenant_id, agent_id, link_id, target, session_ciphertext)
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (tenant_id, agent_id) DO UPDATE
            SET link_id = EXCLUDED.link_id, target = EXCLUDED.target,
                session_ciphertext = EXCLUDED.session_ciphertext, revision = EXCLUDED.revision,
                attention = NULL, screenshot_ciphertext = NULL
            """,
            tenant_id,
            agent_id,
            link_id,
            target.name,
            ciphertext,
        )


async def enable(tenant_id: UUID, agent_id: UUID, *, expected_revision: UUID | None = None) -> bool:
    return bool(
        await db.execute_count(
            """
        UPDATE agents a SET adapter_config = a.adapter_config || '{"wake":"doorbell"}'::jsonb
        FROM doorbell_sessions d JOIN agent_links l ON l.tenant_id = d.tenant_id AND l.id = d.link_id
        WHERE a.tenant_id = $1 AND a.id = $2 AND a.adapter_type = 'mailbox'
          AND d.tenant_id = a.tenant_id AND d.agent_id = a.id AND d.link_id = a.link_id
          AND d.attention IS NULL AND l.status IN ('pending', 'active')
          AND ($3::uuid IS NULL OR d.revision = $3)
        """,
            tenant_id,
            agent_id,
            expected_revision,
        )
    )


def decode_session(ciphertext: str) -> BrowserSession:
    return BrowserSession(**json.loads(secrets.decrypt(ciphertext)))


async def revoke(tenant_id: UUID, agent_id: UUID) -> str | None:
    """Delete local browser state before giving the owner a chance to sign out remotely."""
    async with db.transaction():
        await db.fetchval("SELECT id FROM agents WHERE tenant_id = $1 AND id = $2 FOR UPDATE", tenant_id, agent_id)
        return await db.fetchval(
            "DELETE FROM doorbell_sessions WHERE tenant_id = $1 AND agent_id = $2 RETURNING session_ciphertext",
            tenant_id,
            agent_id,
        )


async def screenshot(tenant_id: UUID, agent_id: UUID) -> bytes | None:
    ciphertext = await db.fetchval(
        """
        SELECT d.screenshot_ciphertext FROM doorbell_sessions d JOIN agents a
          ON a.tenant_id = d.tenant_id AND a.id = d.agent_id AND a.link_id = d.link_id
        WHERE d.tenant_id = $1 AND d.agent_id = $2
        """,
        tenant_id,
        agent_id,
    )
    return b64decode(secrets.decrypt(ciphertext)) if ciphertext else None


async def _run(
    tenant_id: UUID, agent_id: UUID, link_id: UUID, handoff_public_id: str | None, browser: DoorbellBrowser | None,
    *,
    expected_revision: UUID | None = None,
) -> RingResult:
    async with db.transaction():
        # Serialize browser sends and revocation for this agent across workers. A failed site
        # stays in inbox-check mode until the owner replaces the session.
        row = await db.fetchrow(
            """
            SELECT d.* FROM doorbell_sessions d
            JOIN agents a ON a.tenant_id = d.tenant_id AND a.id = d.agent_id AND a.link_id = d.link_id
            JOIN agent_links l ON l.tenant_id = d.tenant_id AND l.id = d.link_id
            WHERE d.tenant_id = $1 AND d.agent_id = $2 AND d.link_id = $3
              AND l.status IN ('pending', 'active') AND a.adapter_type = 'mailbox'
              AND ($4::uuid IS NULL OR d.revision = $4)
            FOR UPDATE OF d
            """,
            tenant_id,
            agent_id,
            link_id,
            expected_revision,
        )
        if row is None or row["attention"]:
            return RingResult("needs_attention", row["attention"] if row else None)
        try:
            if browser is None:
                browser = configured_browser()
            target = config.target_by_name(row["target"])
            session = decode_session(row["session_ciphertext"])
        except (ImportError, KeyError, ValueError, TypeError, secrets.SecretsError):
            result = BrowserResult("needs_attention", "browser_error")
        else:
            try:
                async with asyncio.timeout(32):
                    result = await browser.ring(target, session, handoff_public_id)
            except TimeoutError:
                result = BrowserResult("uncertain", "timeout")
            except Exception:
                # The provider may carry sensitive state in its error or call trace.
                result = BrowserResult("uncertain", "browser_error")
        refreshed = result.refreshed_session
        if result.outcome == "submitted":
            if refreshed and refreshed.chat_url == session.chat_url and refreshed.state != session.state:
                await db.execute(
                    "UPDATE doorbell_sessions SET session_ciphertext = $3 WHERE tenant_id = $1 AND agent_id = $2",
                    tenant_id,
                    agent_id,
                    _encrypt_session(refreshed),
                )
        else:
            picture = secrets.encrypt(b64encode(result.screenshot).decode("ascii")) if result.screenshot else None
            await db.execute(
                """
                UPDATE doorbell_sessions SET attention = $3, screenshot_ciphertext = $4
                WHERE tenant_id = $1 AND agent_id = $2
                """,
                tenant_id,
                agent_id,
                result.reason or "browser_error",
                picture,
            )
        return RingResult(result.outcome, result.reason)


async def ring(
    tenant_id: UUID, agent_id: UUID, link_id: UUID, handoff_id: UUID, *, browser: DoorbellBrowser | None = None
) -> RingResult:
    if db.in_transaction():
        raise RuntimeError("A doorbell attempt must be committed before contacting the browser.")
    public_id = await db.fetchval(
        """
        INSERT INTO doorbell_rings (tenant_id, handoff_id, outcome)
        SELECT tenant_id, id, 'started' FROM handoffs
        WHERE tenant_id = $1 AND id = $2 AND agent_id = $3 AND link_id = $4 AND state = 'sent'
        ON CONFLICT (tenant_id, handoff_id) DO NOTHING
        RETURNING (SELECT public_id FROM handoffs WHERE tenant_id = $1 AND id = $2)
        """,
        tenant_id,
        handoff_id,
        agent_id,
        link_id,
    )
    if public_id is None:
        recorded = await db.fetchrow(
            """
            SELECT r.outcome, r.reason FROM doorbell_rings r
            JOIN handoffs h ON h.tenant_id = r.tenant_id AND h.id = r.handoff_id
            WHERE r.tenant_id = $1 AND r.handoff_id = $2 AND h.agent_id = $3 AND h.link_id = $4
            """,
            tenant_id,
            handoff_id,
            agent_id,
            link_id,
        )
        if recorded is None:
            return RingResult("needs_attention")
        if recorded["outcome"] == "started":
            return RingResult("uncertain", "unconfirmed")
        return RingResult(**recorded)
    result = await _run(tenant_id, agent_id, link_id, public_id, browser)
    await db.execute(
        "UPDATE doorbell_rings SET outcome = $3, reason = $4 WHERE tenant_id = $1 AND handoff_id = $2",
        tenant_id,
        handoff_id,
        result.outcome,
        result.reason,
    )
    return result


def configured_browser() -> DoorbellBrowser:
    configured = config.backend()
    if configured == "cloudflare":
        from .cloudflare import CloudflareBrowser

        return CloudflareBrowser()
    from .local import PlaywrightBrowser

    return PlaywrightBrowser()


async def ring_test(
    tenant_id: UUID, agent_id: UUID, link_id: UUID, *, expected_revision: UUID | None = None,
) -> RingResult:
    return await _run(tenant_id, agent_id, link_id, None, None, expected_revision=expected_revision)
