import asyncio
import json
import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError
from aiokafka.structs import TopicPartition
from pydantic import ValidationError

from packages.applications.models import ApplicationAction
from services.bot.features.applications.presentation import present_action
from services.bot.features.external_sessions.presentation import platform_menu
from services.bot.features.notifications.models import (
    NotificationEvent,
    NotificationKind,
)
from services.bot.features.notifications.repository import (
    InvalidNotification,
    NotificationsRepository,
)

logger = logging.getLogger(__name__)
MOSCOW = ZoneInfo("Europe/Moscow")


def split_telegram_text(text: str, limit: int = 4000) -> list[str]:
    messages = []
    chunk = []
    units = 0
    for character in text:
        size = 2 if ord(character) > 0xFFFF else 1
        if units + size > limit:
            messages.append("".join(chunk))
            chunk, units = [], 0
        chunk.append(character)
        units += size
    if chunk:
        messages.append("".join(chunk))
    return messages or [""]


def is_inside_window(current: time, start: time, end: time) -> bool:
    if start < end:
        return start <= current < end
    if start > end:
        return current >= start or current < end
    return False


def _obsolete_action(row) -> bool:
    return (
        row["kind"] == NotificationKind.APPLICATION_ACTION_REQUIRED
        and row["application_id"] is not None
        and (
            row["application_status"] != "awaiting_user"
            or row["duplicate_of"] is not None
        )
    )


def _window_open(row, now: datetime) -> bool:
    current = now.astimezone(MOSCOW).time()
    start = row["window_start"] or time(9, 0)
    end = row["window_end"] or time(19, 0)
    return is_inside_window(current, start, end)


def notification_is_eligible(row, now: datetime | None = None) -> bool:
    return not _obsolete_action(row) and _window_open(row, now or datetime.now(MOSCOW))


def render_notification(data: dict):
    event = NotificationEvent.model_validate(data)
    payload = event.payload

    if payload.kind == NotificationKind.APPLICATION_ACTION_REQUIRED:
        if payload.data is not None:
            action = ApplicationAction.model_validate(payload.data)
            return present_action(action)
        return split_telegram_text(payload.text or "Требуется действие."), None

    text = payload.text
    if payload.kind == NotificationKind.REFRESH_AUTH:
        text = text or (
            "Необходимо подключить аккаунт площадки или восстановить авторизацию. "
            "Выберите площадку и действие:"
        )
        keyboard = platform_menu()
    else:
        keyboard = None

    return split_telegram_text(text), keyboard


async def accept_message(repository, value):
    if value is None:
        raise InvalidNotification("Empty Kafka value")
    data = json.loads(value)
    event = NotificationEvent.model_validate(data)
    if (
        event.payload.kind == NotificationKind.APPLICATION_ACTION_REQUIRED
        and event.payload.data is not None
    ):
        # Validate action data before persisting; malformed messages belong in DLQ.
        ApplicationAction.model_validate(event.payload.data)
    await repository.accept(event, data)


async def ensure_dlq_topic(brokers: str, dlq_topic: str) -> None:
    admin = AIOKafkaAdminClient(bootstrap_servers=brokers)
    try:
        await admin.start()
        try:
            await admin.create_topics(
                [NewTopic(name=dlq_topic, num_partitions=1, replication_factor=1)]
            )
        except TopicAlreadyExistsError:
            pass
    finally:
        await admin.close()


async def process_notification_message(
    repository,
    producer,
    consumer,
    message,
    dlq_topic: str,
) -> None:
    try:
        await accept_message(repository, message.value)
    except (
        json.JSONDecodeError,
        UnicodeDecodeError,
        ValidationError,
        InvalidNotification,
    ) as error:
        # A poison event is committed only after it is durably copied to DLQ.
        await producer.send_and_wait(
            dlq_topic,
            key=message.key,
            value=message.value,
            headers=[
                ("reason", type(error).__name__.encode()),
                ("original_topic", message.topic.encode()),
                ("original_partition", str(message.partition).encode()),
                ("original_offset", str(message.offset).encode()),
            ],
        )
        logger.warning(
            "Invalid notification moved to DLQ: topic=%s partition=%s offset=%s reason=%s",
            message.topic,
            message.partition,
            message.offset,
            type(error).__name__,
        )

    # Database errors and DLQ send errors propagate; the offset is not committed.
    await consumer.commit(
        {TopicPartition(message.topic, message.partition): message.offset + 1}
    )


async def consume(repository, brokers, topic, group, dlq_topic):
    await ensure_dlq_topic(brokers, dlq_topic)
    consumer = AIOKafkaConsumer(
        topic,
        bootstrap_servers=brokers,
        group_id=group,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    producer = AIOKafkaProducer(
        bootstrap_servers=brokers,
        enable_idempotence=True,
        acks="all",
    )
    try:
        await producer.start()
        await consumer.start()
        async for message in consumer:
            await process_notification_message(
                repository,
                producer,
                consumer,
                message,
                dlq_topic,
            )
    finally:
        await consumer.stop()
        await producer.stop()


async def _send_part(repository, bot, row) -> None:
    try:
        messages, keyboard = render_notification(row["data"])
        index = row["next_part"]
        if index >= len(messages):
            await repository.cancel(row)
            return
        last = index == len(messages) - 1
        await bot.send_message(
            chat_id=row["telegram_id"],
            text=messages[index],
            parse_mode=None,
            reply_markup=keyboard if last else None,
            request_timeout=20,
        )
    except TelegramRetryAfter as error:
        await repository.retry(row, max(error.retry_after, 1))
    except TelegramAPIError:
        await repository.retry(row)
    except Exception:
        await repository.retry(row)
        raise
    else:
        await repository.delivered(row, last)


async def deliver_once(repository: NotificationsRepository, bot) -> bool:
    after = None
    page_size = 100
    while True:
        candidates = await repository.pending_candidates(page_size, after=after)
        now = datetime.now(MOSCOW)
        for candidate in candidates:
            # Closed windows are temporary. Stale actions can be retired immediately.
            if not _obsolete_action(candidate) and not _window_open(candidate, now):
                continue
            row = await repository.claim(candidate["event_id"])
            if row is None:
                continue
            # The application or settings may have changed since the page was read.
            if not notification_is_eligible(row):
                if _obsolete_action(row):
                    await repository.cancel(row)
                else:
                    await repository.release(row)
                continue
            await _send_part(repository, bot, row)
            return True
        if len(candidates) < page_size:
            return False
        last = candidates[-1]
        after = last["created_at"], last["event_id"]


async def deliver(repository, bot):
    while True:
        if not await deliver_once(repository, bot):
            await asyncio.sleep(1)


async def supervise(factory):
    while True:
        try:
            await factory()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Notifications worker failed")
        await asyncio.sleep(5)
