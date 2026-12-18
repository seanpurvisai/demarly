"""Sign the exact event body and verify receiver ownership over guarded HTTPS."""

import asyncio
import base64
import hmac
import json
from datetime import UTC, datetime
from secrets import token_urlsafe
from uuid import uuid4

import httpx

from demarly import net

TIMEOUT_SECONDS = 5
CALLBACK_ERRORS = (TimeoutError, httpx.HTTPError, httpx.InvalidURL, net.UnsafeUrlError)


def signing_key(value: str) -> bytes:
    if not value.startswith("whsec_"):
        raise ValueError("Expected a Standard Webhooks signing secret.")
    key = base64.b64decode(value[6:], validate=True)
    if not 24 <= len(key) <= 64:
        raise ValueError("Expected a Standard Webhooks signing key of 24 to 64 bytes.")
    return key


def callback_url(value: str) -> str:
    if "#" in value:
        raise net.UnsafeUrlError("The callback URL cannot contain a fragment.")
    return str(net.check_url(value, allow_local=False))


def _signed_request(
    subscription_id: str, event_id: str, payload: dict, keys: list[bytes]
) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    timestamp = str(int(datetime.now(UTC).timestamp()))
    message = f"{event_id}.{timestamp}.".encode() + body
    signatures = [base64.b64encode(hmac.digest(key, message, "sha256")).decode("ascii") for key in keys]
    return body, {
        "Content-Type": "application/json",
        "Accept-Encoding": "identity",
        "webhook-id": event_id,
        "webhook-timestamp": timestamp,
        "webhook-signature": " ".join(f"v1,{signature}" for signature in signatures),
        "X-MCP-Subscription-Id": subscription_id,
    }


async def verify(url: str, subscription_id: str, secret: str) -> bool:
    challenge = token_urlsafe(32)
    body, headers = _signed_request(
        subscription_id,
        f"msg_verification_{uuid4().hex}",
        {"type": "verification", "challenge": challenge},
        [signing_key(secret)],
    )
    raw = bytearray()
    async with (
        asyncio.timeout(TIMEOUT_SECONDS),
        net.safe_client(allow_local=False, timeout=TIMEOUT_SECONDS) as client,
        client.stream("POST", url, content=body, headers=headers) as response,
    ):
        if not response.is_success or response.headers.get("content-encoding", "identity") != "identity":
            return False
        async for chunk in response.aiter_bytes(chunk_size=1024):
            raw.extend(chunk)
            if len(raw) > 4096:
                return False
    try:
        decoded = json.loads(raw)
    except (ValueError, RecursionError):
        return False
    echo = decoded.get("challenge") if isinstance(decoded, dict) else None
    return isinstance(echo, str) and hmac.compare_digest(echo.encode("utf-8", "surrogatepass"), challenge.encode())


async def send(url: str, subscription_id: str, event: dict, keys: list[bytes]) -> int:
    body, headers = _signed_request(subscription_id, event["eventId"], event, keys)
    async with (
        asyncio.timeout(TIMEOUT_SECONDS),
        net.safe_client(allow_local=False, timeout=TIMEOUT_SECONDS) as client,
        client.stream("POST", url, content=body, headers=headers) as response,
    ):
        return response.status_code
