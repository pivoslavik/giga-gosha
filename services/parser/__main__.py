import asyncio
import logging

from aiohttp import ClientSession, ClientTimeout, web
from aiokafka import AIOKafkaProducer
from aiokafka.admin import AIOKafkaAdminClient, NewTopic
from aiokafka.errors import TopicAlreadyExistsError
from asyncpg import Pool
from pydantic import ValidationError

from packages.runtime.db.config import DatabaseConfig
from packages.runtime.db.db import add_new_connection
from .config import ParserConfig
from .outbox import publisher_loop
from .scheduler import scheduler_loop

logging.basicConfig(level=logging.INFO)


async def ensure_topic(config: ParserConfig) -> None:
    admin = AIOKafkaAdminClient(bootstrap_servers=config.kafka_brokers.split(","))
    try:
        await admin.start()
        try:
            await admin.create_topics(
                [
                    NewTopic(
                        name=config.kafka_matching_topic,
                        num_partitions=config.kafka_partitions,
                        replication_factor=config.kafka_replication_factor,
                    )
                ]
            )
        except TopicAlreadyExistsError:
            pass
    finally:
        await admin.close()


async def create_application() -> web.Application:
    config = ParserConfig()
    pool: Pool | None = None
    session: ClientSession | None = None
    producer: AIOKafkaProducer | None = None
    producer_started = False
    try:
        pool = await add_new_connection(DatabaseConfig())
        session = ClientSession(timeout=ClientTimeout(total=config.request_timeout))
        await ensure_topic(config)
        producer = AIOKafkaProducer(
            bootstrap_servers=config.kafka_brokers.split(","),
            enable_idempotence=True,
            acks="all",
        )
        await producer.start()
        producer_started = True

        async def health(_request: web.Request) -> web.Response:
            async with pool.acquire() as connection:
                await connection.execute("SELECT 1")
            return web.json_response({"service": "parser", "status": "ok"})

        async def startup(app: web.Application) -> None:
            app["parser_tasks"] = [
                asyncio.create_task(
                    scheduler_loop(pool, session, config), name="parser-scheduler"
                ),
                asyncio.create_task(
                    publisher_loop(pool, producer, config), name="parser-outbox"
                ),
            ]

        async def cleanup(app: web.Application) -> None:
            for task in app.get("parser_tasks", []):
                task.cancel()
            await asyncio.gather(*app.get("parser_tasks", []), return_exceptions=True)
            await producer.stop()
            await session.close()
            await pool.close()

        app = web.Application()
        app.router.add_get("/health", health)
        app.on_startup.append(startup)
        app.on_cleanup.append(cleanup)
        return app
    except BaseException:
        if producer and producer_started:
            await producer.stop()
        if session and not session.closed:
            await session.close()
        if pool:
            await pool.close()
        raise


if __name__ == "__main__":
    try:
        web.run_app(
            create_application(),
            host="0.0.0.0",
            port=ParserConfig().health_port,
            access_log=None,
            print=None,
        )
    except ValidationError as error:
        raise SystemExit("Invalid parser configuration") from error
