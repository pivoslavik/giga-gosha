from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AutoApplyConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUTO_APPLY_")
    hourly_limit: int = Field(default=20, ge=0, le=2**63 - 1)
