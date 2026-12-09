from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class DispatchConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="KAFKA_", extra="ignore")

    applications_enabled: bool = False
    brokers: str = "kafka:9092"
    applications_topic: str = "applications.dispatch.v1"
    applications_dlq_topic: str = "applications.dispatch.invalid.v1"
    applications_group: str = "integration.applications.v1"
    applications_partitions: int = Field(default=1, ge=1)
    applications_replication_factor: int = Field(default=1, ge=1)
    notifications_topic: str = "notifications.requested"
