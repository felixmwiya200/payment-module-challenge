from functools import lru_cache
import os
from pathlib import Path
import re
from typing import Any
import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_VAR_PATTERN = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


def _expand_env_placeholders(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_VAR_PATTERN.sub(lambda m: os.getenv(m.group(1), m.group(0)), value)
    if isinstance(value, dict):
        return {k: _expand_env_placeholders(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env_placeholders(item) for item in value]
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "sandbox"
    database_url: str = "postgresql://istem_user:istem_pass@localhost:5432/istem_payments"
    istem_base_url: str = "https://sandbox-api.istem.gov.in"
    istem_api_username: str = "sandbox_user"
    istem_api_password: str = "sandbox_pass"
    istem_dry_run: bool = True
    gateway_webhook_secret: str = "sandbox_hmac_secret_key"
    gateway_api_base_url: str = ""
    gateway_api_key: str = ""
    gateway_api_secret: str = ""
    replay_window_seconds: int = 300
    auth_mode: str = "headers"
    auth_hmac_secret: str = ""
    api_keys_json: str = "{}"
    reconciliation_interval_seconds: int = 0
    max_istem_sync_attempts: int = 10

    def load_adapter_config(self) -> dict[str, Any]:
        cfg_path = Path("config") / f"{self.app_env}.yaml"
        if not cfg_path.exists():
            cfg_path = Path("config/sandbox.yaml")
        with cfg_path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        return _expand_env_placeholders(raw)


@lru_cache
def get_settings() -> Settings:
    return Settings()