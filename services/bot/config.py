from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class BotConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BOT_")
    token: SecretStr = SecretStr("")
    integration_url: str = "http://integration:8080"
    integration_token: SecretStr = SecretStr("")
    ml_url: str = "http://ml:8080"
    health_port: int = 8080
    applications_enabled: bool = False
    matching_enabled: bool = False
    kafka_notifications_enabled: bool = False
    notifications_group: str = "bot.application-notifications.v1"
    notifications_dlq_topic: str = "notifications.invalid.v1"
