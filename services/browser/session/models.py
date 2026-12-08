from pydantic import BaseModel, ConfigDict, Field

from packages.platforms import PlatformSource


class Account(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: int = Field(gt=0)
    source: PlatformSource
