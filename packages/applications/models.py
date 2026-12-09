from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    model_validator,
)

from packages.platforms import PlatformSource


class ApplicationStatus(StrEnum):
    READY = "ready"
    QUEUED = "queued"
    SENDING = "sending"
    AWAITING_USER = "awaiting_user"
    SENT = "sent"
    REJECTED = "rejected"
    UNKNOWN = "unknown"


class AttemptStatus(StrEnum):
    QUEUED = "queued"
    SENDING = "sending"
    AWAITING_USER = "awaiting_user"
    SENT = "sent"
    REJECTED = "rejected"
    UNKNOWN = "unknown"
    FAILED = "failed"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DispatchCommand(Model):
    type: Literal["application.dispatch"]
    dispatch_id: UUID
    application_id: UUID


class ApplicationCandidate(Model):
    source: PlatformSource
    vacancy_id: str = Field(min_length=1)
    resume_id: str = Field(min_length=1)
    vacancy_revision: int | None = Field(default=None, gt=0)
    score: FiniteFloat | None = None
    cover_letter: str | None = None
    questions: list[dict[str, Any]] = Field(default_factory=list)
    answers: dict[str, Any] = Field(default_factory=dict)


class CreateApplicationRequest(Model):
    telegram_id: int = Field(gt=0, le=2**63 - 1)
    candidate: ApplicationCandidate


class CreateApplicationResponse(Model):
    application_id: UUID
    status: ApplicationStatus
    created: bool


class DispatchRequest(Model):
    telegram_id: int = Field(gt=0, le=2**63 - 1)
    dispatch_id: UUID


class DispatchResponse(Model):
    application_id: UUID
    dispatch_id: UUID


class UserQuestion(Model):
    model_config = ConfigDict(populate_by_name=True)

    question_id: str = Field(alias="questionId", min_length=1)
    text: str = Field(min_length=1)


class ApplicationAction(Model):
    reason: str = Field(min_length=1)
    vacancy_url: str = Field(
        pattern=r"^https://(hh\.ru/vacancy|career\.habr\.com/vacancies)/[0-9]+$"
    )
    cover_letter: str | None = Field(default=None, min_length=1)
    instructions: str = Field(min_length=1)
    questions: list[UserQuestion] = Field(default_factory=list)


class ApplicationState(Model):
    application_id: UUID
    status: ApplicationStatus
    dispatch_id: UUID | None = None
    reason: str | None = None
    external_application_id: str | None = None
    sent_at: AwareDatetime | None = None
    action: ApplicationAction | None = None


class Application(Model):
    application_id: UUID
    user_id: int = Field(gt=0)
    source: PlatformSource
    vacancy_id: str = Field(min_length=1)
    resume_id: str = Field(min_length=1)
    vacancy_revision: int | None = Field(default=None, gt=0)
    cover_letter: str | None = None
    questions: list[dict[str, Any]] = Field(default_factory=list)
    answers: dict[str, Any] = Field(default_factory=dict)


class ClaimedAttempt(Model):
    dispatch_id: UUID
    claim_token: UUID
    application: Application


class PlatformResult(Model):
    status: AttemptStatus
    reason: str | None = None
    external_application_id: str | None = None
    sent_at: AwareDatetime | None = None
    action: ApplicationAction | None = None

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if self.action is not None and self.status != AttemptStatus.AWAITING_USER:
            raise ValueError("Only awaiting_user may contain an action")
        if self.action is not None and self.reason != self.action.reason:
            raise ValueError("Action and result reasons must match")
        if self.status in {AttemptStatus.QUEUED, AttemptStatus.SENDING}:
            raise ValueError("Platform result must be terminal")
        if self.status == AttemptStatus.SENT:
            if self.sent_at is None:
                raise ValueError("sent requires confirmed sent_at")
        elif self.sent_at is not None or self.external_application_id is not None:
            raise ValueError("Only sent may contain confirmation")
        return self
