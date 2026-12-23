import asyncio

import pytest

from packages.platforms import PlatformSource
from services.bot.backend.resumes.models import ParsedResume, ResumeSummary
from services.bot.backend.resumes.service import (
    InvalidResume,
    MAX_RESUME_SIZE,
    ResumeService,
)


class FakeParser:
    def __init__(self):
        self.calls = []

    async def parse(self, filename, content):
        self.calls.append((filename, content))
        return ParsedResume(
            resumeId="test-resume-1",
            title="Backend developer",
            text="Worked with Python and PostgreSQL.",
            lastPositionTitle="Backend developer",
        )


class FakeRepository:
    def __init__(self):
        self.saved = []
        self.resumes = []

    async def replace(self, user_id, source, title, parsed):
        self.saved.append((user_id, source, title, parsed))

    async def list_for_user(self, user_id):
        return list(self.resumes)


def test_pdf_is_parsed_and_saved_for_the_selected_platform():
    async def run():
        parser = FakeParser()
        repository = FakeRepository()
        service = ResumeService(repository, parser)

        result = await service.upload(
            user_id=42,
            source=PlatformSource.HH,
            title="Go backend",
            filename="resume.pdf",
            content_type="application/pdf",
            content=b"%PDF-1.7 test",
        )

        assert result == ResumeSummary(
            resume_id="test-resume-1",
            title="Go backend",
            last_position_title="Backend developer",
            source=PlatformSource.HH,
        )
        assert len(parser.calls) == 1
        assert repository.saved[0][:3] == (
            42,
            PlatformSource.HH,
            "Go backend",
        )

    asyncio.run(run())


@pytest.mark.parametrize(
    ("filename", "content_type", "content"),
    [
        ("resume.docx", "application/pdf", b"%PDF-1.7"),
        ("resume.pdf", "application/msword", b"%PDF-1.7"),
        ("resume.pdf", "application/pdf", b"not a pdf"),
        ("resume.pdf", "application/pdf", b""),
        ("resume.pdf", "application/pdf", b"%PDF-" + b"x" * MAX_RESUME_SIZE),
    ],
)
def test_invalid_files_are_rejected_before_ml(filename, content_type, content):
    async def run():
        parser = FakeParser()
        repository = FakeRepository()
        service = ResumeService(repository, parser)

        with pytest.raises(InvalidResume):
            await service.upload(
                42,
                PlatformSource.HABR,
                "Resume",
                filename,
                content_type,
                content,
            )

        assert parser.calls == []
        assert repository.saved == []

    asyncio.run(run())


def test_title_must_not_be_empty():
    async def run():
        service = ResumeService(FakeRepository(), FakeParser())

        with pytest.raises(InvalidResume):
            await service.upload(
                42,
                PlatformSource.HH,
                " ",
                "resume.pdf",
                "application/pdf",
                b"%PDF-1.7",
            )

    asyncio.run(run())


def test_parser_failure_does_not_replace_active_resume():
    async def run():
        class FailedParser:
            async def parse(self, filename, content):
                raise RuntimeError("parse failed")

        repository = FakeRepository()
        service = ResumeService(repository, FailedParser())

        with pytest.raises(RuntimeError):
            await service.upload(
                42,
                PlatformSource.HH,
                "New title",
                "resume.pdf",
                "application/pdf",
                b"%PDF-1.7",
            )

        assert repository.saved == []

    asyncio.run(run())
