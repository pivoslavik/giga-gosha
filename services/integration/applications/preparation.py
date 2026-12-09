from typing import Any, Protocol
from uuid import UUID

from aiohttp import ClientSession, ClientTimeout
from pydantic import Field, model_validator

from packages.applications.models import (
    Application,
    ApplicationAction,
    AttemptStatus,
    Model,
    PlatformResult,
    UserQuestion,
)
from packages.platforms import PlatformSource

from .platform import PreparationNeedsUser, PreparedApplication


def vacancy_url(application: Application) -> str:
    identifier = application.vacancy_id.removeprefix(f"{application.source.value}:")
    if not identifier.isascii() or not identifier.isdecimal():
        raise ValueError("A numeric platform vacancy ID is required")
    base = {
        PlatformSource.HH: "https://hh.ru/vacancy/",
        PlatformSource.HABR: "https://career.habr.com/vacancies/",
    }[application.source]
    return base + identifier


class CoverLetterResponse(Model):
    cover_letter: str | None = Field(alias="coverLetter", min_length=1)
    questions: list[UserQuestion] = Field(alias="questionsForUser")

    @model_validator(mode="after")
    def validate_content(self):
        if self.cover_letter is not None and not self.cover_letter.strip():
            raise ValueError("Cover letter must not be blank")
        if (self.cover_letter is None) != bool(self.questions):
            raise ValueError("Expected either a cover letter or questions")
        if len({q.question_id for q in self.questions}) != len(self.questions):
            raise ValueError("Question IDs must be unique")
        return self


class CoverLetterRequest(Model):
    application_id: UUID = Field(alias="applicationId")
    user_id: str = Field(alias="userId", min_length=1)
    vacancy_id: str = Field(alias="vacancyId", min_length=1)
    vacancy_revision: int = Field(alias="vacancyRevision", gt=0)
    resume_id: str = Field(alias="resumeId", min_length=1)
    employer_questions: list[dict[str, Any]] = Field(alias="employerQuestions")
    answers: dict[str, Any]


class CoverLetters(Protocol):
    async def generate(self, application: Application) -> CoverLetterResponse: ...


class MLCoverLetters:
    def __init__(self, session: ClientSession, url: str) -> None:
        self._session = session
        self._url = url.rstrip("/")

    async def generate(self, application: Application) -> CoverLetterResponse:
        if application.vacancy_revision is None:
            raise ValueError("ML generation requires vacancy_revision")
        identifier = application.vacancy_id.removeprefix(f"{application.source.value}:")
        payload = CoverLetterRequest(
            applicationId=application.application_id,
            userId=str(application.user_id),
            vacancyId=f"{application.source.value}:{identifier}",
            vacancyRevision=application.vacancy_revision,
            resumeId=application.resume_id,
            employerQuestions=application.questions,
            answers=application.answers,
        )
        async with self._session.post(
            self._url + "/cover-letters/generate",
            json=payload.model_dump(mode="json", by_alias=True),
            timeout=ClientTimeout(total=30),
            allow_redirects=False,
        ) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError(f"ML generation failed: HTTP {response.status}")
            return CoverLetterResponse.model_validate(await response.json())


class ApplicationPreparation:
    def __init__(self, letters: CoverLetters | None = None) -> None:
        self._letters = letters

    async def cover_letter(self, application: Application) -> str:
        # A supplied letter can be used in a demo before the ML service exists.
        if application.cover_letter and application.cover_letter.strip():
            return application.cover_letter
        if self._letters is None:
            raise RuntimeError("Cover letter missing and ML is not configured")
        response = await self._letters.generate(application)
        if response.questions:
            raise PreparationNeedsUser(
                ApplicationAction(
                    reason="employer_questions_required",
                    vacancy_url=vacancy_url(application),
                    instructions="Ответьте на вопросы для подготовки отклика.",
                    questions=response.questions,
                )
            )
        assert response.cover_letter is not None
        return response.cover_letter


class PlatformGateway(Protocol):
    """Account-scoped transport; preparation must not submit an application.

    Implementations obtain an account-scoped grant, verify authentication and
    (for HH) the selected external resume. Missing auth, CAPTCHA, required PDF
    or answers raise PreparationNeedsUser. Any resources acquired during a
    failed/cancelled preparation must be released by the implementation.
    """

    async def prepare(
        self, application: Application, cover_letter: str
    ) -> PreparedApplication: ...


class PreparedWithLetter:
    def __init__(
        self, prepared: PreparedApplication, cover_letter: str, url: str
    ) -> None:
        self._prepared = prepared
        self.cover_letter = cover_letter
        self._url = url

    async def send(self) -> PlatformResult:
        result = await self._prepared.send()
        if result.status == AttemptStatus.AWAITING_USER:
            action = result.action or ApplicationAction(
                reason=result.reason or "platform_requires_user",
                vacancy_url=self._url,
                instructions="Завершите отклик на площадке.",
            )
            action = action.model_copy(
                update={"cover_letter": self.cover_letter, "vacancy_url": self._url}
            )
            return PlatformResult(
                status=AttemptStatus.AWAITING_USER,
                reason=action.reason,
                action=action,
            )
        return result

    async def close(self) -> None:
        await self._prepared.close()
