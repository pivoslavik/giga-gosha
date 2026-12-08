from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr
from packages.platforms import PlatformSource

JobKind = Literal["login", "restore", "check_auth", "delete"]
ACTIVE_STATUSES = ("queued", "starting", "ready")


class JobRequest(BaseModel):
    telegram_id: int = Field(gt=0)
    message_id: int = Field(gt=0)
    source: PlatformSource
    kind: JobKind = "login"


class Assignment(BaseModel):
    id: UUID
    attempt: UUID
    user_id: int = Field(gt=0)
    source: PlatformSource
    kind: JobKind
    capability: SecretStr = Field(min_length=32)
    viewer_token: SecretStr = Field(min_length=32)
