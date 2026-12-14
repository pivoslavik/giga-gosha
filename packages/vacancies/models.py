from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from packages.platforms import PlatformSource


class Vacancy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: PlatformSource
    vacancy_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=512)
    url: HttpUrl
    company: str | None = Field(default=None, max_length=512)
    description: str = Field(default="", max_length=50_000)
    location: str | None = Field(default=None, max_length=512)
    remote: bool | None = None
    salary: dict[str, Any] | None = None
    experience: str | None = None
    employment: str | None = None
    schedule: str | None = None
    skills: list[str] = Field(default_factory=list)
    published_at: datetime | None = None
    raw: dict[str, Any] = Field(default_factory=dict)


class MatchingVacancyEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    event_id: UUID
    event_type: str = "vacancy.created"
    occurred_at: datetime
    vacancy: Vacancy
