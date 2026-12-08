import json
import logging
from aiokafka import AIOKafkaConsumer
from .models import VacancyUpsertedEvent
from .service import IndexingService

logger = logging.getLogger(__name__)

class VacancyConsumer:
    def __init__(self, bootstrap_servers: str, topic: str, group_id: str, service: IndexingService):
        self.consumer = AIOKafkaConsumer(
            topic,
            bootstrap_servers=bootstrap_servers,
            group_id=group_id,
            value_deserializer=lambda v: json.loads(v.decode("utf-8")),
            auto_offset_reset="earliest",
            enable_auto_commit=False, # Коммитим только после записи в БД
        )
        self.service = service

    async def start(self) -> None:
        await self.consumer.start()
        try:
            async for msg in self.consumer:
                try:
                    event = VacancyUpsertedEvent(**msg.value)
                    await self.service.handle_event(event)
                    await self.consumer.commit() # Подтверждаем прочтение
                except Exception:
                    logger.exception("Failed to process message")
        finally:
            await self.consumer.stop()