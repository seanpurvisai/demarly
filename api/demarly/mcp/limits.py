"""Limits for the MCP endpoint: settings, and a per-link token bucket.

Settings are environment variables (prefix `MCP_`), read when the app starts:

| Variable | Default | Meaning |
|---|---|---|
| `MCP_RATE_LIMIT_PER_MINUTE` | 120 | Sustained requests per minute per link (every POST counts). |
| `MCP_RATE_LIMIT_BURST` | 60 | Bucket size: requests a link may send at once after being idle. |
| `MCP_MAX_BODY_BYTES` | 1048576 | Largest accepted request body; larger bodies get 413. |
| `MCP_TOOL_TIMEOUT_SECONDS` | 60 | A tool call running longer ends with a `timeout` tool error. |

The bucket lives in process memory. With several API processes each process keeps its own bucket,
so the effective limit is the configured one times the number of processes.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from demarly.config import API_DIR, REPO_ROOT


class McpSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MCP_",
        env_file=(REPO_ROOT / ".env", API_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_ignore_empty=True,
    )

    rate_limit_per_minute: float = Field(default=120, gt=0)
    rate_limit_burst: int = Field(default=60, ge=1)
    max_body_bytes: int = Field(default=1024 * 1024, ge=1024)
    tool_timeout_seconds: float = Field(default=60, gt=0)


def load_settings() -> McpSettings:
    if os.environ.get("DEMARLY_NO_ENV_FILE", "").lower() in ("1", "true", "yes"):
        return McpSettings(_env_file=None)  # type: ignore[call-arg]
    return McpSettings()


@dataclass
class _Bucket:
    tokens: float
    updated: float


class RateLimiter:
    """Token bucket per key. `take(key)` returns 0 when the request may go ahead, otherwise the
    number of seconds until one token is available (for `Retry-After`)."""

    _PRUNE_AT = 10_000

    def __init__(self, per_minute: float, burst: int, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.rate = per_minute / 60.0  # tokens per second
        self.burst = float(burst)
        self._clock = clock
        self._buckets: dict[Hashable, _Bucket] = {}

    def take(self, key: Hashable) -> float:
        now = self._clock()
        bucket = self._buckets.get(key)
        if bucket is None:
            if len(self._buckets) >= self._PRUNE_AT:
                self._prune(now)
            bucket = self._buckets[key] = _Bucket(self.burst, now)
        else:
            bucket.tokens = min(self.burst, bucket.tokens + (now - bucket.updated) * self.rate)
            bucket.updated = now
        if bucket.tokens >= 1.0:
            bucket.tokens -= 1.0
            return 0.0
        return (1.0 - bucket.tokens) / self.rate

    def _prune(self, now: float) -> None:
        """Forget buckets that have refilled completely; they behave like new ones."""
        full_after = self.burst / self.rate
        for key in [k for k, b in self._buckets.items() if now - b.updated >= full_after]:
            del self._buckets[key]


def retry_after_header(seconds: float) -> str:
    return str(max(1, math.ceil(seconds)))
