"""Persist short-lived sign-in handles and fence setup by owner, link and vault revision."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from demarly import db, jobs
from demarly.auth import Principal
from demarly.errors import ApiError, Conflict, NotFound

from . import config, service
from .browser import Target
from .cloudflare import SETUP_SECONDS, BrowserRunError, ChatNotReady, CloudflareBrowser
from .schemas import DoorbellSignIn

_LINK_TARGETS = {"muse": "muse", "grok": "grok_bot"}


def hosted_target(agent: dict) -> Target | None:
    try:
        name = _LINK_TARGETS.get(agent["link_kind"])
        if not name or agent["link_status"] not in {"pending", "active"} or config.backend() != "cloudflare":
            return None
        config.cloudflare_credentials()
        return config.target_by_name(name)
    except (KeyError, ValueError):
        return None


async def _lock_agent(owner: Principal, agent: dict) -> dict:
    current = await db.fetchrow(
        """
        SELECT (adapter_config->>'wake' = 'doorbell') IS TRUE AS enabled
        FROM agents WHERE tenant_id = $1 AND id = $2
          AND link_id IS NOT DISTINCT FROM $3 AND adapter_type = 'mailbox' FOR UPDATE
        """,
        owner.tenant_id, agent["id"], agent["link_id"],
    )
    if current is None:
        raise NotFound("Mailbox agent or link changed. Refresh and try again.")
    return current


async def _pending(owner: Principal, agent_id: UUID) -> dict | None:
    return await db.fetchrow(
        """
        SELECT *, expires_at > clock_timestamp() AS active
        FROM doorbell_sign_ins
        WHERE tenant_id = $1 AND agent_id = $2 AND owner_id = $3
        FOR UPDATE
        """,
        owner.tenant_id, agent_id, owner.user_id,
    )


async def _delete(tenant_id: UUID, agent_id: UUID, setup_id: UUID) -> None:
    await db.execute(
        "DELETE FROM doorbell_sign_ins WHERE tenant_id = $1 AND agent_id = $2 AND id = $3",
        tenant_id, agent_id, setup_id,
    )


async def start(owner: Principal, agent: dict, target: Target, browser: CloudflareBrowser) -> DoorbellSignIn:
    live = None
    try:
        async with db.transaction():
            await _lock_agent(owner, agent)
            previous = await _pending(owner, agent["id"])
            if previous:
                await browser.close(previous["browser_id"])
                await _delete(owner.tenant_id, agent["id"], previous["id"])
            saved = await service.session_status(owner.tenant_id, agent["id"])
            expires_at = datetime.now(UTC) + timedelta(seconds=SETUP_SECONDS)
            live = await browser.start_sign_in(target)
            setup_id = await db.fetchval(
                """
                INSERT INTO doorbell_sign_ins
                    (tenant_id, agent_id, link_id, owner_id, target, browser_id, tab_id, expected_revision, expires_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                RETURNING id
                """,
                owner.tenant_id, agent["id"], agent["link_id"], owner.user_id, target.name, live.browser_id,
                live.tab_id, saved["revision"] if saved else None, expires_at,
            )
            await jobs.enqueue(
                "doorbell.expire_sign_in",
                {"agent_id": str(agent["id"]), "setup_id": str(setup_id), "browser_id": live.browser_id},
                tenant_id=owner.tenant_id, run_at=expires_at,
            )
        return DoorbellSignIn(id=setup_id, live_view_url=live.url, expires_at=expires_at)
    except BaseException:
        if live:
            await browser.close_quietly(live.browser_id)
        raise


async def finish(
    owner: Principal, agent: dict, setup_id: UUID, target: Target, browser: CloudflareBrowser,
) -> None:
    async with db.transaction():
        await _lock_agent(owner, agent)
        pending = await _pending(owner, agent["id"])
        if not pending or pending["id"] != setup_id:
            raise NotFound("Browser sign-in not found.")
        if not pending["active"] or pending["link_id"] != agent["link_id"] or pending["target"] != target.name:
            raise Conflict("This browser sign-in expired or the agent changed. Start sign-in again.")
        try:
            captured = await browser.capture(target, pending["browser_id"], pending["tab_id"])
            verified = await browser.verify(target, captured)
        except ChatNotReady as exc:
            raise Conflict(str(exc), code="doorbell_chat_not_ready") from None
        await browser.close(pending["browser_id"])
        await service.save_session(
            owner.tenant_id, agent["id"], agent["link_id"], target, verified,
            expected_revision=pending["expected_revision"],
        )
        await _delete(owner.tenant_id, agent["id"], setup_id)


async def cancel(owner: Principal, agent: dict, setup_id: UUID, browser: CloudflareBrowser) -> None:
    async with db.transaction():
        await _lock_agent(owner, agent)
        pending = await _pending(owner, agent["id"])
        if not pending or pending["id"] != setup_id:
            raise NotFound("Browser sign-in not found.")
        await browser.close(pending["browser_id"])
        await _delete(owner.tenant_id, agent["id"], setup_id)


async def disconnect(owner: Principal, agent: dict, browser: CloudflareBrowser | None) -> None:
    async with db.transaction():
        await _lock_agent(owner, agent)
        pending = await _pending(owner, agent["id"])
        if pending:
            if browser:
                await browser.close_quietly(pending["browser_id"])
            await _delete(owner.tenant_id, agent["id"], pending["id"])
        await service.revoke(owner.tenant_id, agent["id"])
        await db.execute(
            """
            UPDATE agents SET adapter_config = adapter_config - 'wake'
            WHERE tenant_id = $1 AND id = $2 AND link_id = $3 AND adapter_config->>'wake' = 'doorbell'
            """,
            owner.tenant_id, agent["id"], agent["link_id"],
        )


async def test_and_enable(owner: Principal, agent: dict, target: Target) -> None:
    async with db.transaction():
        current = await _lock_agent(owner, agent)
        row = await service.session_status(owner.tenant_id, agent["id"])
        if not row or row["attention"] or row["target"] != target.name:
            raise Conflict("Save a working browser session first.")
        if current["enabled"]:
            return
        revision = row["revision"]
        result = await service.ring_test(owner.tenant_id, agent["id"], agent["link_id"], expected_revision=revision)
        if result.outcome == "submitted" and not await service.enable(
            owner.tenant_id, agent["id"], expected_revision=revision,
        ):
            raise Conflict("The browser session changed during the test. Refresh and try again.")
    if result.outcome != "submitted":
        raise Conflict(result.detail, code="doorbell_test_failed")


@jobs.job_handler("doorbell.expire_sign_in", max_attempts=4, timeout=12)
async def expire_sign_in(job: jobs.Job) -> None:
    browser = CloudflareBrowser()
    await browser.close(job.payload["browser_id"])
    await _delete(job.tenant_id, UUID(job.payload["agent_id"]), UUID(job.payload["setup_id"]))


def provider_unavailable(exc: BrowserRunError | ValueError) -> ApiError:
    message = str(exc) if isinstance(exc, BrowserRunError) else "Cloudflare Browser Run is unavailable."
    return ApiError(message, status_code=503, code="doorbell_browser_unavailable")
