from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ParserConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PARSER_", extra="ignore")

    health_port: int = Field(default=8080, ge=1, le=65535)
    search_queries: list[str] = Field(
        default_factory=lambda: ["разработчик", "тестировщик"]
    )
    hh_api_url: str = "https://api.hh.ru"
    habr_url: str = "https://career.habr.com"
    hh_user_agent: str = "GigaGosha/1.0 (vacancy parser; educational project)"
    request_timeout: float = Field(default=20, gt=0, le=120)
    per_page: int = Field(default=50, ge=1, le=100)
    max_pages: int = Field(default=20, ge=1, le=40)
    interval_minutes: int = Field(default=10, ge=1, le=60)
    fetch_details: bool = True
    timezone: str = "Europe/Moscow"
    working_hour_start: int = Field(default=9, ge=0, le=23)
    working_hour_end: int = Field(default=19, ge=1, le=23)
    kafka_brokers: str = "kafka:9092"
    kafka_matching_topic: str = "matching.jobs.v1"
    kafka_partitions: int = Field(default=1, ge=1)
    kafka_replication_factor: int = Field(default=1, ge=1)
