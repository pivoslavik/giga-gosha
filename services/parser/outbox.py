import asyncio
import logging
from uuid import UUID, uuid4

from aiokafka import AIOKafkaProducer
from asyncpg import Pool

from .config import ParserConfig

logger = logging.getLogger(__name__)


async def publish_once(
    pool: Pool,
    producer: AIOKafkaProducer,
    config: ParserConfig,
    batch_size: int = 50,
) -> int:
    claim_token = uuid4()
    async with pool.acquire() as connection:
        async with connection.transaction():
            rows = await connection.fetch(
                """
                WITH pending AS (
                    SELECT event_id
                    FROM matching_outbox
                    WHERE published_at IS NULL
                      AND (lease_until IS NULL OR lease_until < clock_timestamp())
                    ORDER BY created_at
                    FOR UPDATE SKIP LOCKED
                    LIMIT $1
                )
                UPDATE matching_outbox AS outbox
                SET claim_token = $2,
                    lease_until = clock_timestamp() + INTERVAL '1 minute',
                    attempts = attempts + 1
                FROM pending
                WHERE outbox.event_id = pending.event_id
                RETURNING outbox.event_id, outbox.payload
                """,
                batch_size,
                claim_token,
            )

    sent = 0
    for row in rows:
        event_id: UUID = row["event_id"]
        try:
            await producer.send_and_wait(
                config.kafka_matching_topic,
                key=str(event_id).encode(),
                value=(
                    row["payload"].encode()
                    if isinstance(row["payload"], str)
                    else row["payload"]
                ),
                headers=[
                    ("event_id", str(event_id).encode()),
                    ("schema_version", b"1"),
                ],
            )
        except Exception:
            async with pool.acquire() as connection:
                await connection.execute(
                    """
                    UPDATE matching_outbox
                    SET claim_token = NULL, lease_until = NULL,
                        last_error = 'kafka_publish_failed'
                    WHERE event_id = $1 AND claim_token = $2
                    """,
                    event_id,
                    claim_token,
                )
            logger.exception("Could not publish matching event %s", event_id)
            continue
        async with pool.acquire() as connection:
            await connection.execute(
                """
                UPDATE matching_outbox
                SET published_at = clock_timestamp(),
                    claim_token = NULL, lease_until = NULL, last_error = NULL
                WHERE event_id = $1 AND claim_token = $2
                """,
                event_id,
                claim_token,
            )
        sent += 1
    return sent


async def publisher_loop(
    pool: Pool, producer: AIOKafkaProducer, config: ParserConfig
) -> None:
    while True:
        try:
            published = await publish_once(pool, producer, config)
            if not published:
                await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Matching outbox publisher failed")
            await asyncio.sleep(5)
