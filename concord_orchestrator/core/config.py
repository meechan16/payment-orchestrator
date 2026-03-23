from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = Field(default="development")
    log_level: str = Field(default="INFO")

    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres@localhost:5432/concord"
    )
    redis_url: str = Field(default="redis://localhost:6379/0")
    aws_region: str = Field(default="ap-south-1")
    aws_endpoint_url: str | None = Field(default=None)
    payments_queue_url: str = Field(default="https://example.com/payments")
    payments_dlq_url: str = Field(default="https://example.com/payments-dlq")
    audit_bucket_name: str = Field(default="concord-audit-local")

    idempotency_lock_ttl_seconds: int = Field(default=60)
    idempotency_record_ttl_seconds: int = Field(default=86_400)
    payment_max_retry_count: int = Field(default=5)
    payment_retry_base_seconds: int = Field(default=5)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
