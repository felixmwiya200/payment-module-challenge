from functools import lru_cache
from pathlib import Path
from typing import Any
import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "sandbox"
    database_url: str = "postgresql://istem_user:istem_pass@localhost:5432/istem_payments"
    istem_base_url: str = "https://sandbox-api.istem.gov.in"
    istem_api_username: str = "sandbox_user"
    istem_api_password: str = "sandbox_pass"
    istem_dry_run: bool = True
    gateway_webhook_secret: str = "sandbox_hmac_secret_key"
    replay_window_seconds: int = 300

    def load_adapter_config(self) -> dict[str, Any]:
        cfg_path = Path("config") / f"{self.app_env}.yaml"
        if not cfg_path.exists():
            cfg_path = Path("config/sandbox.yaml")
        with cfg_path.open("r", encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}


@lru_cache
def get_settings() -> Settings:
    return Settings()
