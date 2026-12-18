"""Local owner commands. Run in the interactive Windows session, outside the API server."""

import argparse
import asyncio
import sys

from playwright.async_api import Error

from demarly import db, secrets
from demarly.auth import ensure_local_owner
from demarly.errors import ApiError

from . import service
from .browser import GROK_BOT, TARGETS
from .local import capture_session, open_page


async def _run(args: argparse.Namespace) -> int:
    await db.init_pool()
    try:
        owner = await ensure_local_owner()
        tenant_id = owner.tenant_id
        agent = await service.owner_agent(tenant_id, args.agent)
        agent_id, link_id = agent["id"], agent["link_id"]
        previous = await service.session_status(tenant_id, agent_id)
        target = TARGETS[args.target] if args.action == "sign-in" else TARGETS.get(
            previous["target"] if previous else GROK_BOT.name
        )
        if args.action == "revoke":
            ciphertext = await service.revoke(tenant_id, agent_id)
            print("Demarly's saved session and screenshot have been deleted.")
            if ciphertext and args.sign_out:
                session = service.decode_session(ciphertext)
                if target is None or not target.is_chat(session.chat_url):
                    raise ValueError("Open the provider's account settings to revoke the remote session.")
                async with open_page(headed=True, session=session) as page:
                    await page.goto(session.chat_url, wait_until="domcontentloaded", timeout=20_000)
                    await asyncio.to_thread(input, "Sign out in Chromium, then press Enter to close it. ")
            return 0
        if link_id is None:
            raise ValueError("Connect this mailbox agent to Demarly through MCP first.")
        if args.action == "sign-in":
            async with open_page(headed=True) as page:
                await page.goto(target.entry_url, wait_until="domcontentloaded", timeout=20_000)
                await asyncio.to_thread(
                    input, "Sign in, open the intended one-to-one agent chat, then press Enter here. "
                )
                session = await capture_session(page, target)
                await service.save_session(
                    tenant_id,
                    agent_id,
                    link_id,
                    target,
                    session,
                    expected_revision=previous["revision"] if previous else None,
                )
            print("Saved the selected chat and encrypted browser session.")
            return 0
        if args.action == "enable":
            if not await service.enable(tenant_id, agent_id):
                raise ValueError("Save a working browser session first.")
            print("Doorbell wakes are enabled for this mailbox agent.")
            return 0
        result = await service.ring_test(tenant_id, agent_id, link_id)
        print(result.detail)
        return 0 if result.outcome == "submitted" else 1
    finally:
        await db.close_pool()


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage a local mailbox doorbell.")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("sign-in", "ring-test", "enable", "revoke"):
        command = commands.add_parser(action)
        command.add_argument("agent", help="The mailbox agent's Demarly public ID (agt_...)")
        if action == "sign-in":
            command.add_argument("--target", choices=sorted(TARGETS), default=GROK_BOT.name)
        if action == "revoke":
            command.add_argument("--sign-out", action="store_true", help="open Chromium for manual vendor sign-out")
    args = parser.parse_args()
    try:
        return asyncio.run(_run(args))
    except (ApiError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    except (Error, secrets.SecretsError):
        print(
            "Could not open or restore the browser session. Check the Chromium install and local secrets key.",
            file=sys.stderr,
        )
    except (EOFError, KeyboardInterrupt):
        print("Closed the browser.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
