from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class NotificationKind(StrEnum):
    REFRESH_AUTH = "refresh_auth"
    AUTO_APPLY_DIGEST = "auto_apply_digest"
    ERROR_MESSAGES = "error_messages"
    APPLICATION_ACTION_REQUIRED = "application_action_required"


class NotificationPayload(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    user_id: str = Field(
        alias="userId",
        min_length=1,
        max_length=19,
        pattern=r"^[1-9][0-9]*$",
    )
    kind: NotificationKind
    text: str | None = None
    application_id: UUID | None = Field(default=None, alias="applicationId")
    data: dict[str, Any] | None = None

    @field_validator("user_id")
    @classmethod
    def validate_user_id_range(cls, value: str) -> str:
        if int(value) > 2**63 - 1:
            raise ValueError("userId exceeds the PostgreSQL BIGINT range")
        return value

    @model_validator(mode="after")
    def validate_payload(self):
        if self.kind in {
            NotificationKind.AUTO_APPLY_DIGEST,
            NotificationKind.ERROR_MESSAGES,
        } and (self.text is None or not self.text.strip()):
            raise ValueError(f"{self.kind.value} needs non-empty text")
        if self.kind == NotificationKind.APPLICATION_ACTION_REQUIRED:
            if self.data is not None and self.application_id is None:
                raise ValueError("action data requires applicationId")
            if self.data is None and not (self.text and self.text.strip()):
                raise ValueError(
                    "application_action_required needs text or action data"
                )
        return self


class NotificationEvent(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    event_id: UUID = Field(alias="eventId")
    type: Literal["notification.requested"]
    version: Literal[1]
    occurred_at: AwareDatetime = Field(alias="occurredAt")
    payload: NotificationPayload
