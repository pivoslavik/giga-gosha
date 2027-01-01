import asyncio
import json
from datetime import datetime, time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from services.bot.features.notifications.models import (
    NotificationEvent,
    NotificationKind,
)
from services.bot.features.notifications.service import (
    accept_message,
    is_inside_window,
    notification_is_eligible,
    process_notification_message,
    render_notification,
    split_telegram_text,
)


def make_event(kind, **payload):
    return {
        "eventId": str(uuid4()),
        "type": "notification.requested",
        "version": 1,
        "occurredAt": "2026-12-20T10:00:00Z",
        "payload": {
            "userId": "42",
            "kind": kind,
            **payload,
        },
    }


def test_issue_contract_example_is_accepted():
    event = {
        "eventId": "550e8400-e29b-41d4-a716-446655440000",
        "type": "notification.requested",
        "version": 1,
        "occurredAt": "2026-11-26T13:00:00Z",
        "payload": {
            "userId": "42",
            "kind": "auto_apply_digest",
            "text": "За час отправлен 1 отклик: Стажёр Go backend",
        },
    }
    parsed = NotificationEvent.model_validate(event)
    assert parsed.payload.user_id == "42"
    assert parsed.payload.application_id is None


@pytest.mark.parametrize(
    "kind",
    [
        NotificationKind.REFRESH_AUTH,
        NotificationKind.AUTO_APPLY_DIGEST,
        NotificationKind.ERROR_MESSAGES,
    ],
)
def test_generic_notification_kinds_are_validated(kind):
    event = NotificationEvent.model_validate(make_event(kind.value, text="Сообщение"))
    assert event.payload.kind == kind


def test_application_action_can_omit_optional_application_id():
    event = make_event(
        "application_action_required",
        text="Требуется завершить действие.",
    )
    parsed = NotificationEvent.model_validate(event)
    assert parsed.payload.application_id is None
    messages, keyboard = render_notification(event)
    assert messages == ["Требуется завершить действие."]
    assert keyboard is None


def test_action_keyboard_requires_an_application_id():
    event = make_event(
        "application_action_required",
        data={
            "reason": "employer_questions_required",
            "vacancy_url": "https://hh.ru/vacancy/123",
            "instructions": "Ответьте на вопросы",
            "questions": [],
        },
    )
    with pytest.raises(ValidationError, match="requires applicationId"):
        NotificationEvent.model_validate(event)
    event["payload"]["applicationId"] = str(uuid4())
    messages, keyboard = render_notification(event)
    assert messages
    assert keyboard.inline_keyboard[0][0].url == "https://hh.ru/vacancy/123"


def test_non_numeric_internal_user_id_is_rejected():
    event = make_event("error_messages", text="Ошибка")
    event["payload"]["userId"] = "user-42"
    with pytest.raises(ValidationError):
        NotificationEvent.model_validate(event)


def test_accept_message_persists_supported_event():
    class FakeRepository:
        def __init__(self):
            self.accepted = []

        async def accept(self, event, raw_event):
            self.accepted.append((event, raw_event))

    repository = FakeRepository()
    event = make_event("error_messages", text="Не удалось выполнить операцию")
    asyncio.run(accept_message(repository, json.dumps(event).encode()))
    assert len(repository.accepted) == 1
    assert repository.accepted[0][0].payload.kind == NotificationKind.ERROR_MESSAGES


def test_refresh_auth_notification_has_account_keyboard():
    messages, keyboard = render_notification(make_event("refresh_auth"))
    assert messages
    assert "авторизацию" in messages[0]
    assert keyboard.inline_keyboard


def test_other_notifications_render_their_text():
    event = make_event("auto_apply_digest", text="За час отправлен 1 отклик")
    messages, keyboard = render_notification(event)
    assert messages == ["За час отправлен 1 отклик"]
    assert keyboard is None


def test_notification_window_handles_day_and_overnight_ranges():
    assert is_inside_window(time(9, 0), time(9, 0), time(19, 0))
    assert is_inside_window(time(18, 59), time(9, 0), time(19, 0))
    assert not is_inside_window(time(19, 0), time(9, 0), time(19, 0))
    assert is_inside_window(time(23, 30), time(23, 0), time(7, 0))
    assert is_inside_window(time(6, 59), time(23, 0), time(7, 0))
    assert not is_inside_window(time(7, 0), time(23, 0), time(7, 0))


@pytest.mark.parametrize("with_application", [True, False])
def test_action_required_waits_for_window_and_checks_status(with_application):
    row = {
        "kind": "application_action_required",
        "application_id": uuid4() if with_application else None,
        "application_status": "awaiting_user",
        "duplicate_of": None,
        "window_start": None,
        "window_end": None,
    }
    night = datetime.fromisoformat("2026-12-20T03:00:00+03:00")
    morning = datetime.fromisoformat("2026-12-20T06:00:00+00:00")
    assert not notification_is_eligible(row, night)
    assert notification_is_eligible(row, morning)
    if with_application:
        row["application_status"] = "sent"
        assert not notification_is_eligible(row, morning)
        row.update(application_status="awaiting_user", duplicate_of=uuid4())
        assert not notification_is_eligible(row, morning)


def test_digest_waits_for_notification_window():
    now = datetime.fromisoformat("2026-12-20T03:00:00+03:00")
    row = {
        "kind": "auto_apply_digest",
        "window_start": time(9, 0),
        "window_end": time(19, 0),
    }
    assert not notification_is_eligible(row, now)


def test_invalid_then_valid_message_reaches_repository_and_commits_both_offsets():
    class FakeRepository:
        def __init__(self):
            self.accepted = []

        async def accept(self, event, raw_event):
            self.accepted.append(event)

    class FakeProducer:
        def __init__(self):
            self.sent = []

        async def send_and_wait(self, topic, **kwargs):
            self.sent.append((topic, kwargs))

    class FakeConsumer:
        def __init__(self):
            self.commits = []

        async def commit(self, offsets):
            self.commits.append(offsets)

    repository = FakeRepository()
    producer = FakeProducer()
    consumer = FakeConsumer()
    invalid = SimpleNamespace(
        value=b'{"unknown":"event"}',
        key=b"42",
        topic="notifications.requested",
        partition=0,
        offset=7,
    )
    valid = SimpleNamespace(
        value=json.dumps(
            make_event("error_messages", text="После poison event")
        ).encode(),
        key=b"42",
        topic="notifications.requested",
        partition=0,
        offset=8,
    )

    async def run():
        await process_notification_message(
            repository, producer, consumer, invalid, "notifications.invalid.v1"
        )
        await process_notification_message(
            repository, producer, consumer, valid, "notifications.invalid.v1"
        )

    asyncio.run(run())
    assert len(producer.sent) == 1
    assert len(repository.accepted) == 1
    assert len(consumer.commits) == 2


def test_database_failure_does_not_commit_offset_or_go_to_dlq():
    class FakeRepository:
        async def accept(self, event, raw_event):
            raise RuntimeError("database unavailable")

    class FakeProducer:
        async def send_and_wait(self, topic, **kwargs):
            raise AssertionError("database failure must not go to DLQ")

    class FakeConsumer:
        async def commit(self, offsets):
            raise AssertionError("offset must stay uncommitted")

    message = SimpleNamespace(
        value=json.dumps(make_event("error_messages", text="Ошибка")).encode(),
        key=b"42",
        topic="notifications.requested",
        partition=0,
        offset=8,
    )
    with pytest.raises(RuntimeError):
        asyncio.run(
            process_notification_message(
                FakeRepository(),
                FakeProducer(),
                FakeConsumer(),
                message,
                "notifications.invalid.v1",
            )
        )


def test_dlq_failure_leaves_invalid_message_uncommitted():
    message = SimpleNamespace(
        value=b"invalid",
        key=b"42",
        topic="notifications.requested",
        partition=0,
        offset=9,
    )
    producer, consumer = AsyncMock(), AsyncMock()
    producer.send_and_wait.side_effect = RuntimeError("DLQ unavailable")
    with pytest.raises(RuntimeError, match="DLQ unavailable"):
        asyncio.run(
            process_notification_message(
                AsyncMock(), producer, consumer, message, "notifications.invalid.v1"
            )
        )
    consumer.commit.assert_not_awaited()


def test_long_text_is_split_with_utf16_limits():
    messages = split_telegram_text("🙂" * 2500, limit=4000)
    assert len(messages) == 2
    assert all(len(message.encode("utf-16-le")) // 2 <= 4000 for message in messages)
