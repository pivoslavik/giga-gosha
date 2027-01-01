from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiohttp import ClientSession, ClientTimeout
from pydantic import ValidationError

from packages.runtime.db.config import DatabaseConfig
from packages.runtime.db.db import add_new_connection
from packages.runtime.health import health_server
from .config import ParserConfig
from .infrastructure.kafka import KafkaPublisher
from .infrastructure.postgres import ParserRepository
from .registry import ParserRegistry
from .scheduler import scheduler_loop

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


async def main() -> None:
    from aiokafka import AIOKafkaProducer

    config = ParserConfig()
    pool = await add_new_connection(DatabaseConfig())
    session = ClientSession(timeout=ClientTimeout(total=config.request_timeout_seconds))
    producer: Any = None
    producer_started = False
    server = health_server("parser", ("", config.health_port))
    health_task: asyncio.Task | None = None
    runtime_tasks: list[asyncio.Task] = []

    try:
        await KafkaPublisher.ensure_topic(config)
        producer = AIOKafkaProducer(
            bootstrap_servers=config.kafka_brokers.split(","),
            enable_idempotence=True,
            acks="all",
        )
        await producer.start()
        producer_started = True

        repository = ParserRepository(pool)
        registry = ParserRegistry.create(session, config)
        publisher = KafkaPublisher(repository, producer, config)

        health_task = asyncio.create_task(
            asyncio.to_thread(server.serve_forever), name="parser-health"
        )
        runtime_tasks = [
            asyncio.create_task(
                scheduler_loop(repository, registry, config), name="parser-scheduler"
            ),
            asyncio.create_task(publisher.run_forever(), name="parser-kafka-publisher"),
        ]
        await asyncio.gather(*runtime_tasks)
    finally:
        for task in runtime_tasks:
            task.cancel()
        if runtime_tasks:
            await asyncio.gather(*runtime_tasks, return_exceptions=True)
        if health_task is not None:
            await asyncio.to_thread(server.shutdown)
            await health_task
        server.server_close()
        if producer is not None and producer_started:
            await producer.stop()
        await session.close()
        await pool.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ValidationError as error:
        raise SystemExit("Invalid parser configuration") from error
