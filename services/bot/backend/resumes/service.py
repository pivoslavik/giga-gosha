from packages.contracts.resumes import MAX_RESUME_SIZE
from packages.platforms import PlatformSource
from services.bot.backend.resumes.models import ParsedResume, ResumeSummary
from services.bot.backend.resumes.repository import ResumeRepository
from services.bot.features.resumes.client import (
    ResumeParseFailed,
    ResumeParsingClient,
    ResumeServiceUnavailable,
)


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

    async def reuse(self, user_id: int, resume_id: str, target: PlatformSource) -> bool:
        return await self.repository.copy_to_empty_slot(user_id, resume_id, target)

    def validate_upload(
        self,
        title: str,
        filename: str,
        content_type: str | None,
        content: bytes,
    ) -> str:
        clean_title = title.strip()
        if not clean_title or len(clean_title) > 120:
            raise InvalidResume("Resume title must contain 1 to 120 characters")
        if not filename.lower().endswith(".pdf"):
            raise InvalidResume("Resume must be a PDF file")
        if content_type not in (None, "application/pdf"):
            raise InvalidResume("Resume must be a PDF file")
        if not content or len(content) > MAX_RESUME_SIZE:
            raise InvalidResume("Resume file must be between 1 byte and 10 MB")
        if not content.startswith(b"%PDF-"):
            raise InvalidResume("Uploaded file is not a valid PDF")
        return clean_title

    async def parse(
        self,
        title: str,
        filename: str,
        content_type: str | None,
        content: bytes,
    ) -> tuple[str, ParsedResume]:
        clean_title = self.validate_upload(title, filename, content_type, content)
        parsed = await self.parser.parse(filename, content)
        return clean_title, parsed

    async def save_parsed(
        self,
        user_id: int,
        source: PlatformSource,
        title: str,
        parsed: ParsedResume,
    ) -> ResumeSummary:
        await self.repository.replace(user_id, source, title, parsed)
        return ResumeSummary(
            resume_id=parsed.resume_id,
            title=title,
            last_position_title=parsed.last_position_title,
            source=source,
        )

    async def upload(
        self,
        user_id: int,
        source: PlatformSource,
        title: str,
        filename: str,
        content_type: str | None,
        content: bytes,
    ) -> ResumeSummary:
        clean_title, parsed = await self.parse(title, filename, content_type, content)
        return await self.save_parsed(user_id, source, clean_title, parsed)


__all__ = [
    "InvalidResume",
    "MAX_RESUME_SIZE",
    "ResumeParseFailed",
    "ResumeService",
    "ResumeServiceUnavailable",
]
