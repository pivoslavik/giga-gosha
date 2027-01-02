from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from .models import ApplicationAction, Model
from packages.platforms import PlatformSource


class BrowserApplicationLookup(Model):
    job_id: UUID
    job_attempt: UUID
    user_id: int = Field(gt=0)
    application_id: UUID
    source: PlatformSource


class BrowserApplicationIdentity(BrowserApplicationLookup):
    command_id: UUID


class BrowserApplicationRequest(BrowserApplicationIdentity):
    vacancy_id: str = Field(pattern=r"^[0-9]+$")
    cover_letter: str | None = Field(min_length=1)
    use_default_resume: bool = False


class BrowserPreparation(Model):
    status: Literal["ready", "awaiting_user"]
    action: ApplicationAction | None = None

    @model_validator(mode="after")
    def validate_action(self) -> Self:
        if (self.status == "awaiting_user") != (self.action is not None):
            raise ValueError("Only awaiting_user requires an action")
        return self
