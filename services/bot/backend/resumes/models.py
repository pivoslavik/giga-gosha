from pydantic import BaseModel, ConfigDict, Field

from packages.platforms import PlatformSource


class ParsedResume(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    resume_id: str = Field(alias="resumeId", min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1)
    last_position_title: str | None = Field(
        default=None,
        alias="lastPositionTitle",
        max_length=500,
    )


class ResumeSummary(BaseModel):
    resume_id: str
    title: str
    last_position_title: str | None = None
    source: PlatformSource
