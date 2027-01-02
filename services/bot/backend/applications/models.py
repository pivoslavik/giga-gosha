from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl

from packages.applications.models import ApplicationMode, UserQuestion
from packages.platforms import PlatformSource


class AutoApplicationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: UUID
    title: str = Field(min_length=1, max_length=512)
    source: PlatformSource
    url: HttpUrl
    sent_at: AwareDatetime


class AutoApplicationsPage(BaseModel):
    items: list[AutoApplicationSummary]
    has_more: bool
    offset: int = Field(ge=0)
    page_size: int = Field(gt=0, le=20)


class DispatchTask(BaseModel):
    dispatch_id: UUID
    claim_token: UUID
    application_id: UUID
    telegram_id: int
    matching_job_id: str | None
    previous_dispatch_id: UUID | None
    source: PlatformSource
    mode: ApplicationMode
    state: Literal["offer", "pending"]
    title: str
    url: str
    resume_title: str
    score: float | None


class QuestionPrompt(BaseModel):
    dispatch_id: UUID
    question: UserQuestion
    number: int
    total: int
