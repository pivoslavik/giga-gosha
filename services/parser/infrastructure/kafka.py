from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy, VacancyUpsertedEvent
from ..config import ParserConfig
from .postgres import ParserRepository

if TYPE_CHECKING:
    from aiokafka import AIOKafkaProducer

logger = logging.getLogger(__name__)


class KafkaPublisher:
    """Publish changed vacancy revisions from the PostgreSQL-backed queue."""

    def __init__(
        self,
        repository: ParserRepository,
        producer: "AIOKafkaProducer",
        config: ParserConfig,
    ) -> None:
        self.repository = repository
        self.producer = producer
        self.config = config

    @staticmethod
    async def ensure_topic(config: ParserConfig) -> None:
        from aiokafka.admin import AIOKafkaAdminClient, NewTopic
        from aiokafka.errors import TopicAlreadyExistsError

        admin = AIOKafkaAdminClient(bootstrap_servers=config.kafka_brokers.split(","))
        try:
            await admin.start()
            try:
                await admin.create_topics(
                    [
                        NewTopic(
                            name=config.kafka_topic,
                            num_partitions=config.kafka_partitions,
                            replication_factor=config.kafka_replication_factor,
                        )
                    ]
                )
            except TopicAlreadyExistsError:
                pass
        finally:
            await admin.close()

    async def publish_once(self) -> int:
        claim_token, rows = await self.repository.claim_vacancies(
            batch_size=self.config.publish_batch_size,
            retry_interval_seconds=self.config.publish_retry_interval_seconds,
            lease_seconds=self.config.publish_lease_seconds,
        )
        published = 0
        for row in rows:
            vacancy = self._vacancy_from_row(row)
            event = VacancyUpsertedEvent(
                eventId=UUID(str(row["pending_event_id"])),
                type=self.config.event_type,
                version=1,
                occurredAt=row["event_occurred_at"],
                payload=vacancy,
            )
            try:
                await self.producer.send_and_wait(
                    self.config.kafka_topic,
                    key=vacancy.vacancy_id.encode("utf-8"),
                    value=event.model_dump_json(by_alias=True).encode("utf-8"),
                )
            except Exception as error:
                await self.repository.mark_publish_failed(
                    vacancy.vacancy_id,
                    vacancy.revision,
                    claim_token,
                    str(error),
                    self.config.publish_error_retry_seconds,
                )
                logger.exception("Could not publish vacancy %s", vacancy.vacancy_id)
                continue

            marked = await self.repository.mark_vacancy_shipped(
                vacancy.vacancy_id, vacancy.revision, claim_token
            )
            if marked:
                published += 1
            else:
                logger.warning(
                    "Vacancy %s revision %s changed while it was being published",
                    vacancy.vacancy_id,
                    vacancy.revision,
                )
        return published

    async def run_forever(self) -> None:
        while True:
            try:
                published = await self.publish_once()
                if published == 0:
                    await asyncio.sleep(self.config.publish_idle_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Kafka publisher cycle failed")
                await asyncio.sleep(self.config.publish_error_retry_seconds)

    @staticmethod
    def _vacancy_from_row(row: dict[str, Any]) -> Vacancy:
        source = PlatformSource(row["source"])
        return Vacancy(
            vacancyId=row["vacancy_id"],
            source=source,
            externalId=row["external_id"],
            url=row["url"],
            title=row["title"],
            responsibilities=row["responsibilities"],
            publishedAt=row["published_at"],
            city=row["city"],
            workFormat=row["work_format"],
            schedule=row["schedule"],
            revision=row["revision"],
        )
