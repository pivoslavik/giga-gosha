from pydantic import BaseModel, ConfigDict, Field

MAX_RESUME_SIZE = 10 * 1024 * 1024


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
