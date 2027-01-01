from typing import Self

from pydantic import Field, PositiveFloat, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ParserConfig(BaseSettings):
    """Explicit runtime configuration for the parser service.

    Values intentionally have no in-code defaults: the deployment environment
    must state which sources, filters and delivery settings it wants to use.
    """

    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", populate_by_name=True
    )

    health_port: int = Field(validation_alias="PARSER_HEALTH_PORT", ge=1, le=65535)
    interval_seconds: int = Field(validation_alias="PARSER_INTERVAL_SECONDS", ge=10)
    initial_lookback_days: int = Field(
        validation_alias="PARSER_INITIAL_LOOKBACK_DAYS", ge=1, le=90
    )
    request_timeout_seconds: float = Field(
        validation_alias="PARSER_REQUEST_TIMEOUT_SECONDS", gt=0, le=120
    )
    max_pages: int = Field(validation_alias="PARSER_MAX_PAGES", ge=1, le=100)
    page_size: int = Field(validation_alias="PARSER_PAGE_SIZE", ge=1, le=100)
    max_concurrent_requests: int = Field(
        validation_alias="PARSER_MAX_CONCURRENT_REQUESTS", ge=1, le=32
    )
    http_user_agent: str = Field(
        validation_alias="PARSER_HTTP_USER_AGENT", min_length=8
    )

    hh_base_url: str = Field(validation_alias="PARSER_HH_BASE_URL")
    hh_search_url: str = Field(validation_alias="PARSER_HH_SEARCH_URL")
    hh_request_interval_min_seconds: PositiveFloat = Field(
        validation_alias="PARSER_HH_REQUEST_INTERVAL_MIN_SECONDS", allow_inf_nan=False
    )
    hh_request_interval_max_seconds: PositiveFloat = Field(
        validation_alias="PARSER_HH_REQUEST_INTERVAL_MAX_SECONDS", allow_inf_nan=False
    )
    hh_professional_role_ids: list[int] = Field(
        validation_alias="PARSER_HH_PROFESSIONAL_ROLE_IDS", min_length=1
    )

    habr_api_url: str = Field(validation_alias="PARSER_HABR_API_URL")
    habr_base_url: str = Field(validation_alias="PARSER_HABR_BASE_URL")

    event_type: str = Field(validation_alias="PARSER_EVENT_TYPE")
    kafka_brokers: str = Field(validation_alias="KAFKA_BROKERS")
    kafka_topic: str = Field(validation_alias="KAFKA_VACANCIES_TOPIC")
    kafka_partitions: int = Field(validation_alias="KAFKA_VACANCIES_PARTITIONS", ge=1)
    kafka_replication_factor: int = Field(
        validation_alias="KAFKA_VACANCIES_REPLICATION_FACTOR", ge=1
    )

    publish_idle_seconds: int = Field(
        validation_alias="PARSER_PUBLISH_IDLE_SECONDS", ge=1
    )
    publish_batch_size: int = Field(
        validation_alias="PARSER_PUBLISH_BATCH_SIZE", ge=1, le=500
    )
    detail_refresh_seconds: int = Field(
        validation_alias="PARSER_DETAIL_REFRESH_SECONDS", ge=60
    )
    publish_error_retry_seconds: int = Field(
        validation_alias="PARSER_PUBLISH_ERROR_RETRY_SECONDS", ge=1
    )
    publish_lease_seconds: int = Field(
        validation_alias="PARSER_PUBLISH_LEASE_SECONDS", ge=10
    )

    @model_validator(mode="after")
    def validate_hh_interval(self) -> Self:
        if self.hh_request_interval_min_seconds > self.hh_request_interval_max_seconds:
            raise ValueError("Minimum hh request interval exceeds maximum")
        return self
