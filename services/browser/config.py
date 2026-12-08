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
    port: int = Field(default=8090, ge=1, le=65535)
    origin: str = "http://127.0.0.1:8090"

    ttl_seconds: int = Field(default=900, ge=1, le=86400)
    snapshot_dir: Path = Path("/state/browser")
    novnc_path: Path = Path("/opt/noVNC")
    auth_probe_url: str | None = None
    auth_selector: str | None = None

    @model_validator(mode="after")
    def require_authentication_probe(self) -> "BrowserConfig":
        if self.mode != "delete" and (
            not self.auth_probe_url or not self.auth_selector
        ):
            raise ValueError("Authentication probe URL and selector are required")
        return self
