"""OAuth settings: lifetimes, limits and the web origin of the consent page.

Read from the same environment and `.env` files as `demarly.config.Settings`. The issuer is
`PUBLIC_API_URL` (foundation setting). Values here are optional; the defaults suit a local build.
"""

from __future__ import annotations

import os
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from demarly.config import API_DIR, REPO_ROOT, get_settings


class OAuthSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", API_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_ignore_empty=True,
    )

    # Where the browser is sent to approve or deny (the web app's origin, no trailing slash).
    public_web_url: str = "http://localhost:3100"

    oauth_request_ttl_seconds: int = Field(default=600, ge=60, le=3600)
    oauth_code_ttl_seconds: int = Field(default=90, ge=30, le=600)
    oauth_access_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    oauth_refresh_ttl_days: int = Field(default=30, ge=1, le=365)

    # Per client IP, per hour, for /oauth/register and /oauth/authorize (each its own bucket).
    oauth_register_per_hour: int = Field(default=30, ge=1)
    oauth_authorize_per_hour: int = Field(default=120, ge=1)

    # Client ID metadata documents (CIMD): fetch https client ids. Off -> only registered clients.
    oauth_cimd_enabled: bool = True


@lru_cache(maxsize=1)
def get_oauth_settings() -> OAuthSettings:
    if os.environ.get("DEMARLY_NO_ENV_FILE", "").lower() in ("1", "true", "yes"):
        return OAuthSettings(_env_file=None)  # type: ignore[call-arg]
    return OAuthSettings()


def reset_oauth_settings() -> None:
    get_oauth_settings.cache_clear()


def issuer() -> str:
    """The authorization server's issuer identifier: `PUBLIC_API_URL` without a trailing slash."""
    return get_settings().public_api_url.rstrip("/")


def web_url() -> str:
    return get_oauth_settings().public_web_url.rstrip("/")
