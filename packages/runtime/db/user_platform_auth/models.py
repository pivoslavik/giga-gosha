from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class PlatformSource(StrEnum):
    HH = "hh"
    HABR = "habr"


class UserPlatformAuth(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: int
    source: PlatformSource
    credential_ref: str
