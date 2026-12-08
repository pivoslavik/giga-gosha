from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from packages.platforms import PlatformSource


class BrowserConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BROWSER_")

    user_id: int = Field(gt=0)
    platform: PlatformSource
    mode: Literal["login", "restore", "delete"] = "login"

    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1, le=65535)
    origin: str = "http://127.0.0.1:8080"

    ttl_seconds: int = Field(default=900, ge=1, le=86400)
    snapshot_dir: Path = Path("/state/browser")
    novnc_path: Path = Path("/opt/noVNC")
    auth_probe_url: str | None = None
    auth_selector: str | None = None

    @model_validator(mode="after")
    def require_authentication_probe(self) -> "BrowserConfig":
        if bool(self.auth_probe_url) != bool(self.auth_selector):
            raise ValueError("Provide both authentication probe URL and selector")
        return self
