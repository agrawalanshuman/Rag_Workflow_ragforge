from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://postgres@localhost/ragforge"
    storage_dir: Path = Path("data/documents")
    max_upload_bytes: int = Field(default=50 * 1024 * 1024, gt=0)
    chunk_tokens: int = Field(default=512, gt=0)
    chunk_overlap: int = Field(default=64, ge=0)
    embedding_batch_size: int = Field(default=32, ge=1, le=256)
    embedding_provider: Literal["openai", "local", "fake"] = "openai"
    openai_embedding_model: str = "text-embedding-3-small"
    local_embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    llm_provider: Literal["openai", "anthropic", "fake"] = "openai"
    openai_llm_model: str = "gpt-4o-mini"
    anthropic_llm_model: str = "claude-sonnet-4-6"
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    provider_encryption_key: SecretStr | None = None
    provider_key_file: Path | None = None
    provider_timeout_seconds: float = Field(default=45, gt=0)
    job_poll_seconds: float = Field(default=0.5, gt=0)
    job_backoff_seconds: float = Field(default=2, gt=0)
    rerank_enabled: bool = False
    rerank_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    worker_metrics_port: int = Field(default=9101, ge=0, le=65535)
    uploads_per_minute: int = Field(default=30, gt=0)
    queries_per_minute: int = Field(default=120, gt=0)

    @model_validator(mode="after")
    def valid_overlap(self) -> Self:
        if self.chunk_overlap >= self.chunk_tokens:
            raise ValueError("CHUNK_OVERLAP must be smaller than CHUNK_TOKENS")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
