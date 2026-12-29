"""Typed pydantic-settings configuration and structured JSON logging."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Dual-LLM Video AI Agent Gateway"
    log_level: str = "INFO"

    # Layer 4: Reasoner (Anthropic Claude Sonnet 5.6)
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-6"
    reasoner_timeout_seconds: float = 25.0

    # Layer 5: Shared state
    redis_url: str = "redis://localhost:6379/0"
    database_url: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/video_ai_agent"
    )
    session_context_ttl_seconds: int = 3600
    session_context_max_turns: int = 10
    session_lock_ttl_seconds: int = 30

    # Layer 2: Gateway auth & CORS
    gateway_secret: str = "dev-gateway-secret-change-in-production"
    session_token_ttl_seconds: int = 900
    webhook_secret: str = ""
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:8000",
            "http://127.0.0.1:8000",
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )

    # Layer 3: Talker
    talker_provider: Literal["nuplex", "livekit"] = "nuplex"
    nuplex_api_url: str = "https://api.nuancelabs.example/v1"
    nuplex_api_key: str = ""
    livekit_url: str = "wss://your-project.livekit.cloud"
    livekit_api_key: str = ""
    livekit_api_secret: str = ""
    gateway_base_url: str = "http://127.0.0.1:8000"


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key in ("request_id", "session_id", "tool_name", "status", "latency_ms"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_json_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(level.upper())
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    root.handlers = [handler]


@lru_cache
def get_settings() -> Settings:
    return Settings()
