from typing import Protocol

from aiohttp import ClientSession, ClientTimeout

from packages.applications.letters import CoverLetterRequest, CoverLetterResponse
from packages.applications.models import (
    Application,
    ApplicationAction,
    AttemptStatus,
    PlatformResult,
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
    def __init__(
        self, letters: CoverLetters | None = None, *, enabled: bool = True
    ) -> None:
        self._enabled = enabled
        self._letters = letters

    async def cover_letter(self, application: Application) -> str | None:
        if not self._enabled:
            return None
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
        self, application: Application, cover_letter: str | None
    ) -> PreparedApplication: ...


class PreparedWithLetter:
    def __init__(
        self, prepared: PreparedApplication, cover_letter: str | None, url: str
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
