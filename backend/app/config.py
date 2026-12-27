"""Settings, read only from environment variables (externalised configuration).

The same image therefore runs in Docker Compose, CI and Azure. No secret has a default value.
"""
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings

ALLOWED_VIDEO_TYPES = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov"}


class Settings(BaseSettings):
    app_version: str = "local"

    # --- Security ---
    # The worker does not issue tokens, so an empty value is only rejected by the API (see main.py).
    jwt_secret: str = ""
    jwt_access_minutes: int = 30
    jwt_refresh_days: int = 1
    cors_allowed_origins: str = "http://localhost:5173"
    # Per-process limits on sign-in, registration and upload grants. Turn off only for load tests.
    rate_limit_enabled: bool = True
    # Reverse proxies in front of the API that append to X-Forwarded-For (Azure Web App = 1).
    trusted_proxies: int = 1

    # --- Azure Cosmos DB for NoSQL. Without a key, the managed identity is used. ---
    cosmos_endpoint: str = "http://localhost:8081"
    cosmos_key: str = ""
    cosmos_database: str = "clipstream"
    cosmos_emulator: bool = False

    # --- Azure Storage. Connection string locally; account name + managed identity in Azure. ---
    azure_storage_connection_string: str = ""
    azure_storage_account_name: str = ""
    azure_storage_container: str = "media"
    # Base URL the *browser* uses, when it differs from the one the containers use (Azurite).
    azure_storage_public_url: str = ""
    jobs_queue: str = "media-jobs"
    sas_upload_minutes: int = 15

    # --- Limits ---
    max_video_bytes: int = 100 * 1024 * 1024
    max_video_seconds: int = 180

    # --- Worker ---
    job_visibility_seconds: int = 300
    job_max_attempts: int = Field(default=4, ge=1)
    job_poll_seconds: float = 2.0
    stale_after_minutes: int = 15

    # --- Azure AI (optional: features degrade gracefully when empty) ---
    azure_language_endpoint: str = ""
    azure_language_key: str = ""
    azure_vision_endpoint: str = ""
    azure_vision_key: str = ""
    ai_timeout_seconds: float = 10

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
