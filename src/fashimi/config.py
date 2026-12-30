"""All configuration comes from the environment. No secret has a default that works in production."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_SECRET = "local-development-only-secret-change-me"  # noqa: S105
ALL_SERVICES = "users,closet,avatar,persona,admin"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FASHIMI_", env_file=".env", extra="ignore")

    env: Literal["local", "production"] = "local"
    # Which services this process exposes. All of them locally, one per container when split.
    services: str = ALL_SERVICES
    run_worker: bool = True
    worker_threads: int = 2

    database_url: str = "postgresql://fashimi:fashimi@localhost:5433/fashimi"
    public_url: str = "http://localhost:8000"

    jwt_secret: SecretStr = SecretStr(LOCAL_SECRET)
    access_token_minutes: int = 60

    storage_backend: Literal["local", "gcs"] = "local"
    storage_dir: Path = Path("data")
    gcs_bucket: str = ""
    max_upload_mb: int = 12

    mail_backend: Literal["outbox", "smtp"] = "outbox"
    mail_from: str = "Fashimi <noreply@example.com>"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")

    # auto: your own GPU when its addresses are set. Otherwise OpenAI understands photos and draws garments, and
    # Gemini draws the avatar and the try-on. With one key, that provider does everything.
    stylist_provider: Literal["auto", "open", "openai", "gemini"] = "auto"
    garment_provider: Literal["auto", "open", "openai", "gemini", "inhouse"] = "auto"
    avatar_provider: Literal["auto", "open", "openai", "gemini", "inhouse"] = "auto"
    try_on_provider: Literal["auto", "open", "openai", "gemini", "inhouse"] = "auto"
    inhouse_model: str = ""  # package.module:ClassName, see ai/inhouse.py
    openai_api_key: SecretStr = SecretStr("")
    gemini_api_key: SecretStr = SecretStr("")
    openai_text_model: str = "gpt-6-luna"
    openai_image_model: str = "gpt-image-2.6-flare"
    gemini_text_model: str = "gemini-3.8-flash"
    gemini_image_model: str = "gemini-3-pro-image"
    ai_timeout_seconds: int = 150
    # Open models, see docs/open-models.md. Empty means not connected.
    open_text_url: str = ""  # an OpenAI-compatible address, such as http://localhost:11434/v1 for Ollama
    open_text_model: str = "qwen3-vl:8b-instruct"
    open_image_url: str = ""  # the server in gpu/, such as http://localhost:8100
    open_timeout_seconds: int = Field(200, le=205)  # a job makes two calls and must end within its lease

    @model_validator(mode="after")
    def _production_is_strict(self) -> "Settings":
        if self.env == "production":
            secret = self.jwt_secret.get_secret_value()
            if secret == LOCAL_SECRET or len(secret) < 32:
                raise ValueError("Set FASHIMI_JWT_SECRET to at least 32 random characters in production")
            if self.mail_backend == "outbox":
                raise ValueError("The outbox mail backend is readable by anyone. Use smtp in production")
        return self

    @property
    def enabled_services(self) -> set[str]:
        chosen = {s.strip() for s in self.services.split(",") if s.strip()}
        unknown = chosen - set(ALL_SERVICES.split(","))
        if unknown:
            raise ValueError(f"Unknown services: {', '.join(sorted(unknown))}")
        return chosen

    @property
    def dev_mailbox(self) -> bool:
        return self.env == "local" and self.mail_backend == "outbox"


@lru_cache
def get_settings() -> Settings:
    return Settings()
