from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class PlatformSource(StrEnum):
    HH = "hh"
    HABR = "habr"


class ExternalSession(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: int
    source: PlatformSource
    credential_ref: str
