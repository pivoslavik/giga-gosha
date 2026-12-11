from packages.platforms import PlatformSource
from services.bot.backend.resumes.models import ResumeSummary
from services.bot.backend.resumes.repository import ResumeRepository
from services.bot.features.resumes.client import (
    ResumeParseFailed,
    ResumeParsingClient,
    ResumeServiceUnavailable,
)

MAX_RESUME_SIZE = 10 * 1024 * 1024


class InvalidResume(ValueError):
    pass


class ResumeService:
    def __init__(
        self,
        repository: ResumeRepository,
        parser: ResumeParsingClient,
    ) -> None:
        self.repository = repository
        self.parser = parser

    async def list_for_user(self, user_id: int) -> list[ResumeSummary]:
        return await self.repository.list_for_user(user_id)

    async def upload(
        self,
        user_id: int,
        source: PlatformSource,
        title: str,
        filename: str,
        content_type: str | None,
        content: bytes,
    ) -> ResumeSummary:
        if not title.strip() or len(title.strip()) > 120:
            raise InvalidResume("Resume title must contain 1 to 120 characters")
        if not filename.lower().endswith(".pdf"):
            raise InvalidResume("Resume must be a PDF file")
        if content_type not in (None, "application/pdf"):
            raise InvalidResume("Resume must be a PDF file")
        if not content or len(content) > MAX_RESUME_SIZE:
            raise InvalidResume("Resume file must be between 1 byte and 10 MB")
        if not content.startswith(b"%PDF-"):
            raise InvalidResume("Uploaded file is not a valid PDF")

        parsed = await self.parser.parse(filename, content)
        await self.repository.replace(user_id, source, title.strip(), parsed)
        return ResumeSummary(
            resume_id=parsed.resume_id,
            title=title.strip(),
            last_position_title=parsed.last_position_title,
            source=source,
        )


__all__ = [
    "InvalidResume",
    "MAX_RESUME_SIZE",
    "ResumeParseFailed",
    "ResumeService",
    "ResumeServiceUnavailable",
]
