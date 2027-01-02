from datetime import datetime, timezone
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import AwareDatetime, Field

from .models import ApplicationAction, ClaimedAttempt, Model


class ActionNotificationPayload(Model):
    user_id: str = Field(alias="userId")
    kind: Literal["application_action_required"] = "application_action_required"
    application_id: UUID = Field(alias="applicationId")
    text: str
    data: ApplicationAction


class DigestPayload(Model):
    user_id: str = Field(alias="userId")
    kind: Literal["auto_apply_digest"] = "auto_apply_digest"
    text: str


class Notification(Model):
    event_id: UUID = Field(alias="eventId")
    type: Literal["notification.requested"] = "notification.requested"
    version: Literal[1] = 1
    occurred_at: AwareDatetime = Field(alias="occurredAt")
    payload: ActionNotificationPayload | DigestPayload = Field(discriminator="kind")


class ActionNotification(Notification):
    payload: ActionNotificationPayload


def action_event_id(dispatch_id: UUID) -> UUID:
    return uuid5(NAMESPACE_URL, f"giga-gosha:application-action:{dispatch_id}")


def action_notification(
    attempt: ClaimedAttempt, action: ApplicationAction
) -> ActionNotification:
    paragraphs = [action.instructions]
    if action.questions:
        paragraphs.append("\n".join(q.text for q in action.questions))
    if action.cover_letter:
        paragraphs.append(action.cover_letter)
    paragraphs.append(action.vacancy_url)
    return ActionNotification(
        eventId=action_event_id(attempt.dispatch_id),
        occurredAt=datetime.now(timezone.utc),
        payload=ActionNotificationPayload(
            userId=str(attempt.application.user_id),
            applicationId=attempt.application.application_id,
            text="\n\n".join(paragraphs),
            data=action,
        ),
    )
