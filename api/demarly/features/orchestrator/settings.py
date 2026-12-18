import json
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr

from demarly import db, secrets
from demarly.config import get_settings
from demarly.errors import BadRequest
from demarly.net import UnsafeUrlError, check_url

from .schemas import Mode, ModelInfo, SettingsUpdate, SettingsView, Source

_SETTINGS_KEY = "orchestrator/settings"


class Config(BaseModel):
    mode: Mode = "rules"
    base_url: str | None = None
    model: str | None = None
    api_key: SecretStr | None = None
    confidence_threshold: float = Field(0.6, ge=0, le=1)

    def view(self, source: Source) -> SettingsView:
        model = None
        if self.mode == "model" and self.base_url and self.model:
            model = ModelInfo(base_url=self.base_url, model=self.model, has_key=bool(self.api_key))
        return SettingsView(mode=self.mode, model=model, confidence_threshold=self.confidence_threshold, source=source)


def env_config() -> Config:
    settings = get_settings()
    if settings.router_model_base_url and settings.router_model:
        try:
            endpoint = validate_endpoint(settings.router_model_base_url)
        except (UnsafeUrlError, BadRequest):
            return Config()
        return Config(
            mode="model",
            base_url=endpoint,
            model=settings.router_model,
            api_key=settings.router_model_api_key,
        )
    return Config()


async def load(tenant_id: UUID) -> tuple[Config, Source]:
    stored = await secrets.get_secret(tenant_id, _SETTINGS_KEY)
    if stored is not None:
        return Config.model_validate_json(stored), "workspace"
    config = env_config()
    return config, "env" if config.mode == "model" else "none"


def validate_endpoint(value: str) -> str:
    url = check_url(value)
    if url.query or url.fragment:
        raise BadRequest("The model URL must not include a query string or fragment.")
    return str(url).rstrip("/")


async def save(tenant_id: UUID, update: SettingsUpdate) -> SettingsView:
    async with db.transaction():
        await db.advisory_xact_lock(f"orchestrator.settings:{tenant_id}")
        current, _ = await load(tenant_id)
        changed = update.model_fields_set
        config = current.model_copy(update={"mode": update.mode})
        if "base_url" in changed:
            config.base_url = validate_endpoint(update.base_url.strip()) if update.base_url else None
        if "model" in changed:
            config.model = (update.model or "").strip() or None
        if "api_key" in changed:
            config.api_key = update.api_key if update.api_key else None
        elif config.base_url != current.base_url:
            # An inherited credential must never follow a workspace override to a new endpoint.
            config.api_key = None
        if update.confidence_threshold is not None:
            config.confidence_threshold = update.confidence_threshold
        if config.mode == "model":
            if not config.base_url or not config.model:
                raise BadRequest("A model base URL and name are required in model mode.")
            config.base_url = validate_endpoint(config.base_url)
        # Persist endpoint, model and credential as one encrypted workspace setting.
        payload = {
            "api_key": config.api_key.get_secret_value() if config.api_key else None,
            **config.model_dump(exclude={"api_key"}),
        }
        await secrets.put_secret(tenant_id, _SETTINGS_KEY, json.dumps(payload))
    return config.view("workspace")
