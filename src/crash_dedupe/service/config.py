from __future__ import annotations

import socket
import uuid
from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables that start with CRASH_DEDUPE_."""

    model_config = SettingsConfigDict(env_prefix="CRASH_DEDUPE_")

    database_url: str = "postgresql://localhost/crash_dedupe"
    redis_url: str = "redis://localhost:6379/0"
    admin_token: SecretStr = Field(min_length=16)
    """Needed for everything except sending events. There is no default on purpose."""

    scorer: str = "auto"
    """auto, model, tracesim or top-frames. auto uses the model when NumPy is installed."""

    stream: str = "crash-dedupe:events"
    max_backlog: int = Field(default=100_000, gt=0)
    """Refuse new events with 503 beyond this, rather than let Redis run out of memory."""
    max_trace_bytes: int = Field(default=256 * 1024, gt=0)
    pool_size: int = Field(default=8, gt=0)

    batch_size: int = Field(default=64, gt=0)
    claim_after_ms: int = Field(default=30_000, gt=0)
    """Take over messages that another worker has held this long without finishing."""
    max_deliveries: int = Field(default=5, gt=0)
    consumer: str = Field(default_factory=lambda: f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}")


@lru_cache
def settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # admin_token comes from the environment
