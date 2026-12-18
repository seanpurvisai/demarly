import os

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from demarly.config import API_DIR, REPO_ROOT

SUPPORTED_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".html": "text/html",
    ".htm": "text/html",
    ".md": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
}


class KnowledgeSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="KB_",
        env_file=(REPO_ROOT / ".env", API_DIR / ".env"),
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )
    max_file_bytes: int = Field(default=20 * 1024**2, ge=1)
    max_upload_bytes: int = Field(default=40 * 1024**2, ge=1)
    max_files: int = Field(default=10, ge=1, le=100)
    max_text_chars: int = Field(default=2_000_000, ge=1)
    max_expanded_bytes: int = Field(default=100 * 1024**2, ge=1)
    allowed_extensions: str = ",".join(SUPPORTED_TYPES)

    @property
    def extensions(self) -> set[str]:
        selected = {f".{part.strip().lower().lstrip('.')}" for part in self.allowed_extensions.split(",")}
        return selected & SUPPORTED_TYPES.keys()


def get_knowledge_settings() -> KnowledgeSettings:
    if os.environ.get("DEMARLY_NO_ENV_FILE", "").lower() in {"1", "true", "yes"}:
        return KnowledgeSettings(_env_file=None)
    return KnowledgeSettings()
