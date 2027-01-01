import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from contextlib import asynccontextmanager

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError
from aiokafka.structs import TopicPartition
from pydantic import BaseModel

logger = logging.getLogger(__name__)


async def ensure_topics(
    brokers: str, names: Iterable[str], partitions: int = 1, replicas: int = 1
) -> None:
    admin = AIOKafkaAdminClient(bootstrap_servers=brokers.split(","))
    try:
        await admin.start()
        for name in names:
            try:
                await admin.create_topics([NewTopic(name, partitions, replicas)])
            except TopicAlreadyExistsError:
                pass
    finally:
        await admin.close()


def producer(brokers: str, *, compress: bool = False) -> AIOKafkaProducer:
    return AIOKafkaProducer(
        bootstrap_servers=brokers.split(","),
        enable_idempotence=True,
        acks="all",
        compression_type="gzip" if compress else None,
        max_request_size=16 * 1024**2 if compress else 1024**2,
    )


def consumer(brokers: str, topic: str, group: str) -> AIOKafkaConsumer:
    return AIOKafkaConsumer(
        topic,
        bootstrap_servers=brokers.split(","),
        group_id=group,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )


@asynccontextmanager
async def publishing(brokers: str):
    # A seven-day result can exceed the default uncompressed size.
    client = producer(brokers, compress=True)
    try:
        await client.start()
        yield client
    finally:
        await client.stop()


async def publish(
    client: AIOKafkaProducer, topic: str, event: BaseModel, key: str
) -> None:
    await client.send_and_wait(
        topic, key=key.encode(), value=event.model_dump_json(by_alias=True).encode()
    )


async def consume(
    client: AIOKafkaConsumer,
    sender: AIOKafkaProducer,
    dlq: str,
    model: type[BaseModel],
    key: Callable,
    handle: Callable,
) -> None:
    """Stop on handler failure so a later offset cannot acknowledge lost work."""
    try:
        await client.start()
        async for message in client:
            try:
                event = model.model_validate_json(message.value or b"")
                if message.key != key(event).encode():
                    raise ValueError("Invalid Kafka key")
            except ValueError:
                await sender.send_and_wait(
                    dlq,
                    key=message.key,
                    value=message.value or b"",
                    headers=[
                        ("original_topic", message.topic.encode()),
                        ("original_partition", str(message.partition).encode()),
                        ("original_offset", str(message.offset).encode()),
                    ],
                )
                logger.warning(
                    "Invalid record moved to %s from %s:%s:%s",
                    dlq,
                    message.topic,
                    message.partition,
                    message.offset,
                )
            else:
                await handle(event)
            await client.commit(
                {TopicPartition(message.topic, message.partition): message.offset + 1}
            )
    finally:
        await client.stop()


async def supervise(factory: Callable[[], Awaitable[None]]) -> None:
    while True:
        try:
            await factory()
        except Exception:
            logger.exception("Kafka worker failed, restarting")
        await asyncio.sleep(5)
