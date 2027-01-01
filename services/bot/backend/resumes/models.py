from pydantic import BaseModel

from packages.contracts.resumes import ParsedResume
from packages.platforms import PlatformSource

__all__ = ["ParsedResume", "ResumeSummary"]


class ResumeSummary(BaseModel):
    resume_id: str
    title: str
    last_position_title: str | None = None
    source: PlatformSource
