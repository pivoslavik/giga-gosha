from typing import Annotated

from pydantic import PositiveInt, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class BotConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BOT_")
    token: SecretStr = SecretStr("")
    allowed_user_ids: Annotated[frozenset[PositiveInt], NoDecode] = frozenset()
    integration_url: str = "http://integration:8080"
    integration_token: SecretStr = SecretStr("")
    ml_url: str = "http://ml:8080"
    health_port: int = 8080
    applications_enabled: bool = False
    junior_dev_qa_only: bool = False
    matching_enabled: bool = False
    kafka_notifications_enabled: bool = False
    notifications_group: str = "bot.application-notifications.v1"
    notifications_dlq_topic: str = "notifications.invalid.v1"

    @field_validator("allowed_user_ids", mode="before")
    @classmethod
    def parse_allowed_user_ids(cls, value):
        if isinstance(value, str):
            return value.split(",") if value.strip() else []
        return value
