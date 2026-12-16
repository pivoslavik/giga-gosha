from datetime import datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    field_validator,
    model_validator,
)

from packages.platforms import PlatformSource


class Vacancy(BaseModel):
    """Canonical vacancy contract shared by all source adapters and ML events."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    vacancy_id: str = Field(alias="vacancyId", min_length=1, max_length=128)
    source: PlatformSource
    external_id: str = Field(alias="externalId", min_length=1, max_length=128)
    url: HttpUrl
    title: str = Field(min_length=1, max_length=512)
    responsibilities: str = Field(min_length=1, max_length=50_000)
    published_at: datetime | None = Field(default=None, alias="publishedAt")
    city: str | None = Field(default=None, max_length=512)
    work_format: str | None = Field(default=None, alias="workFormat", max_length=64)
    schedule: str | None = Field(default=None, max_length=128)
    revision: int = Field(default=1, ge=1)

    @field_validator("responsibilities")
    @classmethod
    def validate_responsibilities(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("responsibilities must not be blank")
        return normalized

    @model_validator(mode="after")
    def validate_vacancy_id(self) -> "Vacancy":
        expected = f"{self.source.value}:{self.external_id}"
        if self.vacancy_id != expected:
            raise ValueError(f"vacancyId must be {expected!r}")
        return self


class VacancyUpsertedEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    event_id: UUID = Field(alias="eventId")
    type: str
    version: int = 1
    occurred_at: datetime = Field(alias="occurredAt")
    payload: Vacancy


# Kept as a source-compatible name for any code importing the previous contract.
MatchingVacancyEvent = VacancyUpsertedEvent
