from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl

from packages.platforms import PlatformSource


class AutoApplicationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    application_id: UUID
    title: str = Field(min_length=1, max_length=512)
    source: PlatformSource
    url: HttpUrl
    sent_at: AwareDatetime


class AutoApplicationsPage(BaseModel):
    items: list[AutoApplicationSummary]
    has_more: bool
    offset: int = Field(ge=0)
    page_size: int = Field(gt=0, le=20)
