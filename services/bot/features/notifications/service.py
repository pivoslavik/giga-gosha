import asyncio
import json
import logging

from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiokafka import AIOKafkaConsumer
from aiokafka.structs import TopicPartition

from packages.applications.notifications import ActionNotification
from ..applications.presentation import present_action

logger = logging.getLogger(__name__)


async def accept_message(repository, value):
    data = json.loads(value)
    if (
        data.get("type") != "notification.requested"
        or data.get("payload", {}).get("kind") != "application_action_required"
    ):
        return
    await repository.accept(ActionNotification.model_validate(data))


async def consume(repository, brokers, topic, group):
    consumer = AIOKafkaConsumer(
        topic,
        bootstrap_servers=brokers,
        group_id=group,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    try:
        await consumer.start()
        async for message in consumer:
            # A failed durable write leaves this offset uncommitted for replay.
            await accept_message(repository, message.value)
            await consumer.commit(
                {TopicPartition(message.topic, message.partition): message.offset + 1}
            )
    finally:
        await consumer.stop()


async def deliver_once(repository, bot):
    row = await repository.claim()
    if row is None:
        return False
    try:
        event = ActionNotification.model_validate(row["data"])
        messages, keyboard = present_action(event.payload.data)
        index = row["next_part"]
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
    return True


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
            logger.exception("Application notifications worker failed")
        await asyncio.sleep(5)
