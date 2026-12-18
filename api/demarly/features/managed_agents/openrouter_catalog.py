"""Cache the OpenRouter text chat models available to the managed inference key."""

import asyncio
import hmac
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx

_MODELS_URL = "https://openrouter.ai/api/v1/models/user"
_CHAT_ENDPOINT = "/api/v1/chat/completions"
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._:+-]*")
_DEFAULT_MODEL = "openai/gpt-oss-20b"
_FRESH_SECONDS = 300
_STALE_SECONDS = 900
_RETRY_SECONDS = 15


@dataclass(frozen=True)
class ModelCatalogue:
    models: dict[str, str]
    unavailable: bool = False


UNAVAILABLE_CATALOGUE = ModelCatalogue({}, unavailable=True)


def _text_chat_models(payload: object) -> dict[str, str]:
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError("OpenRouter model catalogue is invalid.")

    models: dict[str, str] = {}
    for entry in payload["data"]:
        if not isinstance(entry, dict):
            continue
        model_id = entry.get("id")
        if (
            not isinstance(model_id, str)
            or len(model_id) > 200
            or not _MODEL_ID.fullmatch(model_id)
            or model_id.endswith(":batch")
        ):
            continue
        architecture = entry.get("architecture")
        if not isinstance(architecture, dict) or not all(
            isinstance(modalities := architecture.get(field), list) and "text" in modalities
            for field in ("input_modalities", "output_modalities")
        ):
            continue
        endpoints = entry.get("endpoints")
        if isinstance(endpoints, list) and endpoints and _CHAT_ENDPOINT not in endpoints:
            continue
        name = entry.get("name")
        label = " ".join(name.split()) if isinstance(name, str) else ""
        models.setdefault(model_id, label[:200] or model_id)

    # Retain the existing initial choice if OpenRouter still makes it available.
    if _DEFAULT_MODEL in models:
        return {_DEFAULT_MODEL: models.pop(_DEFAULT_MODEL), **models}
    return models


class OpenRouterCatalogue:
    def __init__(
        self, *, transport: httpx.AsyncBaseTransport | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._transport = transport
        self._clock = clock
        self._lock = asyncio.Lock()
        # A process-local challenge lets us detect credential rotation without retaining the API key.
        self._challenge = secrets.token_bytes(32)
        self._key_tag: bytes | None = None
        self._last_success: float | None = None
        self._next_refresh = 0.0
        self._catalogue = UNAVAILABLE_CATALOGUE

    async def get(self, api_key: str) -> ModelCatalogue:
        tag = hmac.digest(api_key.encode(), self._challenge, "sha256")
        async with self._lock:
            if self._key_tag is None or not hmac.compare_digest(self._key_tag, tag):
                self._key_tag = tag
                self._last_success = None
                self._next_refresh = 0.0
                self._catalogue = UNAVAILABLE_CATALOGUE

            if self._clock() >= self._next_refresh:
                await self._refresh(api_key)
            if self._last_success is None or self._clock() - self._last_success > _STALE_SECONDS:
                return UNAVAILABLE_CATALOGUE
            return self._catalogue

    async def _refresh(self, api_key: str) -> None:
        try:
            async with (
                asyncio.timeout(6),
                httpx.AsyncClient(timeout=httpx.Timeout(4, connect=2), transport=self._transport) as client,
            ):
                response = await client.get(_MODELS_URL, headers={"Authorization": f"Bearer {api_key}"})
                response.raise_for_status()
                models = _text_chat_models(response.json())
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            # Temporary upstream errors can use a recent snapshot. Authorization or
            # other permanent request failures invalidate it immediately.
            if status < 500 and status not in {408, 409, 429}:
                self._last_success = None
                self._catalogue = UNAVAILABLE_CATALOGUE
        except (httpx.RequestError, TimeoutError, ValueError):
            pass
        else:
            self._last_success = self._clock()
            self._catalogue = ModelCatalogue(models)
            self._next_refresh = self._last_success + _FRESH_SECONDS
            return

        self._next_refresh = self._clock() + _RETRY_SECONDS


openrouter_catalogue = OpenRouterCatalogue()
