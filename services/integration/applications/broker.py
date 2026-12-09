import asyncio
import logging

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError
from aiokafka.structs import ConsumerRecord, TopicPartition
from pydantic import ValidationError

from packages.applications.models import DispatchCommand
from packages.applications.repository import ApplicationsRepository

from .config import DispatchConfig

logger = logging.getLogger(__name__)


async def ensure_topics(config: DispatchConfig) -> None:
    admin = AIOKafkaAdminClient(bootstrap_servers=config.brokers)
    try:
        await admin.start()
        for name in (
            config.applications_topic,
            config.applications_dlq_topic,
            config.notifications_topic,
        ):
            try:
                await admin.create_topics(
                    [
                        NewTopic(
                            name=name,
                            num_partitions=config.applications_partitions,
                            replication_factor=config.applications_replication_factor,
                        )
                    ]
                )
            except TopicAlreadyExistsError:
                pass
    finally:
        await admin.close()


async def publish_outbox(
    repository: ApplicationsRepository,
    producer: AIOKafkaProducer,
    config: DispatchConfig,
) -> None:
    while True:
        published = await publish_outbox_once(repository, producer, config)
        if not published:
            await asyncio.sleep(1)


async def publish_outbox_once(
    repository: ApplicationsRepository,
    producer: AIOKafkaProducer,
    config: DispatchConfig,
) -> int:
    commands = await repository.pending_outbox()
    for command in commands:
        await producer.send_and_wait(
            config.applications_topic,
            key=str(command.application_id).encode(),
            value=command.model_dump_json().encode(),
        )
        await repository.mark_published(command.dispatch_id)
    return len(commands)


async def consume_commands(
    repository: ApplicationsRepository,
    producer: AIOKafkaProducer,
    config: DispatchConfig,
) -> None:
    consumer = AIOKafkaConsumer(
        config.applications_topic,
        bootstrap_servers=config.brokers,
        group_id=config.applications_group,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
    )
    try:
        await consumer.start()
        async for message in consumer:
            await accept_message(repository, producer, config, message)
            partition = TopicPartition(message.topic, message.partition)
            await consumer.commit({partition: message.offset + 1})
    finally:
        await consumer.stop()


async def publish_notifications(
    repository: ApplicationsRepository,
    producer: AIOKafkaProducer,
    config: DispatchConfig,
) -> None:
    while True:
        if not await publish_notifications_once(repository, producer, config):
            await asyncio.sleep(1)


async def publish_notifications_once(
    repository: ApplicationsRepository,
    producer: AIOKafkaProducer,
    config: DispatchConfig,
) -> int:
    events = await repository.pending_notifications()
    for event in events:
        await producer.send_and_wait(
            config.notifications_topic,
            key=event.payload.user_id.encode(),
            value=event.model_dump_json(by_alias=True).encode(),
        )
        await repository.mark_notification_published(event.event_id)
    return len(events)


async def accept_message(
    repository: ApplicationsRepository,
    producer: AIOKafkaProducer,
    config: DispatchConfig,
    message: ConsumerRecord,
) -> None:
    reason = None
    try:
        command = DispatchCommand.model_validate_json(message.value or b"")
    except ValidationError:
        reason = "invalid_dispatch_command"
    else:
        if not await repository.accept(command):
            reason = "attempt_not_found_or_application_mismatch"

    if reason is None:
        return

    await producer.send_and_wait(
        config.applications_dlq_topic,
        key=message.key,
        value=message.value,
        headers=[
            ("reason", reason.encode()),
            ("original_topic", message.topic.encode()),
            ("original_partition", str(message.partition).encode()),
            ("original_offset", str(message.offset).encode()),
        ],
    )
    logger.warning(
        "Dispatch command moved to DLQ: topic=%s partition=%s offset=%s reason=%s",
        message.topic,
        message.partition,
        message.offset,
        reason,
    )
