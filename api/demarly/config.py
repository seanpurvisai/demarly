"""Settings from environment variables (documented in `.env.example` at the repo root).

Values are read once and cached. Tests that change the environment call `reset_settings()`.
A `.env` file at the repo root or in `api/` is loaded when present; real environment variables win.
An empty value counts as unset. `DEMARLY_NO_ENV_FILE=1` skips the `.env` files (the test suite sets
it so a developer's local keys never leak into tests).
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

API_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = API_DIR.parent

DEFAULT_DATABASE_URL = "postgresql://demarly:demarly@localhost:5433/demarly"
LOCAL_ORIGIN_REGEX = r"^http://(localhost|127\.0\.0\.1|\[::1\])(:[0-9]+)?$"


def is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def _validate_url(name: str, value: str, *, origin: bool = False) -> bool:
    """Validate deployment URLs before using them for consent redirects or browser trust."""
    parts = urlsplit(value)
    if (
        not parts.hostname or parts.scheme not in {"http", "https"} or parts.username is not None
        or re.search(r"[\s\\*?#]", value) or (origin and parts.path) or parts.port == 0
    ):
        raise ValueError(f"{name} requires an exact HTTP(S) {'origin' if origin else 'URL'}.")
    local = is_loopback(parts.hostname)
    if not local and parts.scheme != "https":
        raise ValueError(f"{name} requires HTTPS for non-loopback URLs.")
    return local


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", API_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_ignore_empty=True,
    )

    # --- runtime ---
    database_url: str = DEFAULT_DATABASE_URL
    auth_mode: Literal["local", "jwt", "password"] = "local"
    secrets_key: str | None = None
    data_dir: Path = REPO_ROOT / "data"
    storage_backend: Literal["disk", "r2"] = "disk"
    r2_bucket: str = ""
    r2_endpoint_url: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    public_api_url: str = "http://localhost:8100"
    public_web_url: str = "http://localhost:3100"
    expose_api_docs: bool = False
    trusted_client_ip_header: str = ""
    web_origins: str = ""
    mcp_origins: str = ""
    allow_local_agent_urls: bool = Field(default_factory=lambda data: data.get("auth_mode") == "local")
    auto_migrate: bool = False
    log_level: str = "INFO"
    migrations_dir: Path = REPO_ROOT / "db" / "migrations"
    # Comma-separated feature packages to load (plus "mcp", "oauth", "adapters"). Empty = everything.
    demarly_features: str = ""

    # --- local auth: the single owner created at first start ---
    local_owner_email: str = "owner@demarly.local"
    local_owner_name: str = "Owner"
    local_tenant_name: str = "My workspace"
    orchestrator_name: str = "Demarly"
    # VPS connector binaries served at /releases/vps/<version>/ (default: vps-connector/dist).
    vps_release_dir: str = ""
    vps_release_version: str = "0.1.0"

    # --- owner password auth ---
    owner_password_hash: SecretStr | None = None
    owner_password: SecretStr | None = None

    # --- optional integrations (SPEC §1); empty means "use the offline fallback" ---
    composio_api_key: str | None = None
    router_model_base_url: str | None = None
    router_model_api_key: str | None = None
    router_model: str | None = None
    embeddings_base_url: str | None = None
    embeddings_api_key: str | None = None
    embeddings_model: str | None = None

    # --- database pool ---
    db_pool_min: int = Field(default=1, ge=0)
    db_pool_max: int = Field(default=10, ge=1)

    # --- job worker ---
    jobs_worker: bool = True
    jobs_concurrency: int = Field(default=4, ge=1)
    jobs_poll_interval: float = Field(default=1.0, gt=0)
    jobs_lock_timeout: float = Field(default=120.0, gt=0)

    @field_validator("data_dir", "migrations_dir")
    @classmethod
    def _relative_to_repo_root(cls, value: Path) -> Path:
        """`DATA_DIR=data` means <repo>/data whatever the working directory is."""
        return value if value.is_absolute() else (REPO_ROOT / value).resolve()

    @property
    def web_origin_list(self) -> list[str]:
        public = urlsplit(self.public_web_url)
        origins = [o.strip().rstrip("/") for o in self.web_origins.split(",") if o.strip()]
        return [f"{public.scheme}://{public.netloc.lower()}", *origins]

    def validate_exposure(self, host: str = "127.0.0.1") -> None:
        api_local = _validate_url("PUBLIC_API_URL", self.public_api_url)
        web_local = _validate_url("PUBLIC_WEB_URL", self.public_web_url)
        for name, origins in (("WEB_ORIGINS", self.web_origin_list), ("MCP_ORIGINS", self.mcp_origin_list)):
            for origin in origins:
                _validate_url(name, origin, origin=True)
        if self.auth_mode != "password" and not (is_loopback(host) and api_local and web_local):
            raise ValueError(
                "A public bind address or PUBLIC_API_URL/PUBLIC_WEB_URL requires AUTH_MODE=password, "
                "OWNER_PASSWORD_HASH and SECRETS_KEY. For local mode use only loopback addresses."
            )
        if not (api_local and web_local) and (self.owner_password or not self.owner_password_hash):
            raise ValueError("Public URLs require OWNER_PASSWORD_HASH. Unset plaintext OWNER_PASSWORD.")
        if self.auth_mode == "password" and not (self.owner_password_hash or self.owner_password):
            raise ValueError("AUTH_MODE=password requires OWNER_PASSWORD_HASH or OWNER_PASSWORD.")

    @property
    def mcp_origin_list(self) -> list[str]:
        public = urlsplit(self.public_api_url)
        origins = [o.strip().rstrip("/") for o in self.mcp_origins.split(",") if o.strip()]
        return [f"{public.scheme}://{public.netloc.lower()}", *origins]

    @property
    def blobs_dir(self) -> Path:
        return self.data_dir / "blobs"

    @property
    def composio_configured(self) -> bool:
        return bool(self.composio_api_key)

    @property
    def router_model_configured(self) -> bool:
        return bool(self.router_model_base_url and self.router_model)

    @property
    def embeddings_configured(self) -> bool:
        return bool(self.embeddings_base_url and self.embeddings_model)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    if os.environ.get("DEMARLY_NO_ENV_FILE", "").lower() in ("1", "true", "yes"):
        return Settings(_env_file=None)  # type: ignore[call-arg]
    return Settings()


def reset_settings() -> None:
    """Drop the cached settings so the next `get_settings()` re-reads the environment."""
    get_settings.cache_clear()
