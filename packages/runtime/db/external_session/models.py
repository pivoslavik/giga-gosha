from pydantic import BaseModel, ConfigDict

from packages.platforms import PlatformSource


class ExternalSession(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: int
    source: PlatformSource
    credential_ref: str
