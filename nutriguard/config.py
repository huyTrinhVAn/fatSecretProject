from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8-sig", extra="ignore"
    )

    fatsecret_client_id: str = ""
    fatsecret_client_secret: str = ""
    anthropic_api_key: str | None = None

    agent_model: str = "claude-haiku-5-5"
    agent_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    agent_fallbacks: Literal["default", "off"] = "default"
    agent_max_turns: int = 8

    # file = logs/traces.jsonl (local dev); stdout = one JSON line per trace (Lambda ->
    # CloudWatch Logs -> Logs Insights / Splunk); both
    trace_sink: Literal["file", "stdout", "both"] = "file"

    cache_dir: str = ".cache/fatsecret"
    cache_ttl_hours: float = 24


@lru_cache
def get_settings() -> Settings:
    return Settings()
