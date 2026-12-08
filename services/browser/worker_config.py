from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from packages.platforms import PlatformSource


class AuthProbe(BaseModel):
    url: str
    selector: str


class WorkerConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BROWSER_")
    control_token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    integration_url: str = "http://integration:8080"
    public_origin: str = "http://127.0.0.1:8090"
    ttl_seconds: int = Field(default=900, ge=1, le=86400)
    novnc_path: Path = Path("/opt/noVNC")
    probes: dict[PlatformSource, AuthProbe] = Field(default_factory=dict)
