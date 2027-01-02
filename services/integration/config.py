from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class IntegrationConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INTEGRATION_")
    bot_api_token: SecretStr = Field(min_length=32)
    worker_token: SecretStr = Field(min_length=32)
    worker_url: str = "http://browser:8081"
    viewer_url: str = "http://browser:8080"
    worker_id: str = "browser-1"
    browser_origin: str = "http://127.0.0.1:8090"
    snapshot_dir: Path = Path("/state/browser")
    ml_url: str | None = None
    cover_letters_enabled: bool = True
    hh_browser_enabled: bool = False
    hh_use_default_resume: bool = False
    habr_browser_enabled: bool = False
