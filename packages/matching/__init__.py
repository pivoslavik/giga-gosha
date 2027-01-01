from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    model_validator,
)
from pydantic.alias_generators import to_camel

from packages.platforms import PlatformSource


class Model(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
        str_min_length=1,
    )


Revision = Annotated[int, Field(gt=0, le=2**31 - 1)]
Cursor = Annotated[int, Field(ge=0, le=2**63 - 1)]


class Initial(Model):
    mode: Literal["initial"] = "initial"
    published_from: AwareDatetime


class Incremental(Model):
    mode: Literal["incremental"] = "incremental"
    after_index_cursor: Cursor


class Job(Model):
    job_id: str
    user_id: str
    settings_revision: Revision
    resume_ids_by_source: dict[PlatformSource, str | None]
    search: Annotated[Initial | Incremental, Field(discriminator="mode")]


class Item(Model):
    vacancy_id: str = Field(pattern=r"^(hh|habr):[0-9]+$")
    vacancy_revision: Revision
    resume_id: str
    score: FiniteFloat

    @property
    def source(self) -> PlatformSource:
        return PlatformSource(self.vacancy_id.split(":")[0])


class Result(Model):
    job_id: str
    user_id: str
    settings_revision: Revision
    index_cursor: Cursor
    items: list[Item]

    @model_validator(mode="after")
    def unique_items(self):
        if len({item.vacancy_id for item in self.items}) != len(self.items):
            raise ValueError("Duplicate vacancy")
        return self


class Envelope(Model):
    event_id: str
    version: Literal[1]
    occurred_at: AwareDatetime


class Requested(Envelope):
    type: Literal["matching.requested"]
    payload: Job


class Completed(Envelope):
    type: Literal["matching.completed"]
    payload: Result
