import asyncio
import uuid

from aiohttp import ClientError, ClientSession, ClientTimeout, FormData
from pydantic import ValidationError

from services.bot.backend.resumes.models import ParsedResume


class ResumeParseFailed(RuntimeError):
    """The ML service received the PDF but could not extract a resume."""


class ResumeServiceUnavailable(RuntimeError):
    """The ML service is temporarily unavailable or returned an invalid response."""


class ResumeParsingClient:
    def __init__(self, session: ClientSession, url: str) -> None:
        self.session = session
        self.url = url.rstrip("/")

    async def parse(self, filename: str, content: bytes) -> ParsedResume:
        resume_id = str(uuid.uuid4())
        form = FormData()
        form.add_field("resumeId", resume_id)
        form.add_field(
            "pdf",
            content,
            filename=filename,
            content_type="application/pdf",
        )
        try:
            async with self.session.post(
                f"{self.url}/resumes/parse",
                data=form,
                timeout=ClientTimeout(total=60),
                allow_redirects=False,
            ) as response:
                if response.status in (400, 422, 415):
                    raise ResumeParseFailed(
                        "The PDF could not be parsed by the ML service"
                    )
                if response.status < 200 or response.status >= 300:
                    raise ResumeServiceUnavailable(
                        f"ML service returned HTTP {response.status}"
                    )
                try:
                    parsed = ParsedResume.model_validate(await response.json())
                except (ValueError, ValidationError) as error:
                    raise ResumeServiceUnavailable(
                        "ML service returned an invalid response"
                    ) from error
                if parsed.resume_id != resume_id:
                    raise ResumeServiceUnavailable(
                        "ML service returned a different resumeId"
                    )
                return parsed
        except ResumeParseFailed:
            raise
        except (ClientError, asyncio.TimeoutError) as error:
            raise ResumeServiceUnavailable(
                "ML service is temporarily unavailable"
            ) from error
