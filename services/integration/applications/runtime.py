import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager

from packages.runtime import kafka
from packages.applications.repository import ApplicationsRepository
from packages.platforms import PlatformSource

from .broker import (
    consume_commands,
    ensure_topics,
    publish_notifications,
    publish_outbox,
)
from .config import DispatchConfig
from .digest import digest_loop
from .digest_repository import DigestRepository
from .platform import Platform
from .worker import worker_loop

logger = logging.getLogger(__name__)


async def supervise(name: str, factory: Callable[[], Awaitable[None]]) -> None:
    while True:
        try:
            await factory()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Dispatch component failed: %s", name)
        await asyncio.sleep(5)


@asynccontextmanager
async def dispatch_runtime(
    repository: ApplicationsRepository,
    platforms: Mapping[PlatformSource, Platform],
    config: DispatchConfig,
) -> AsyncIterator[None]:
    await ensure_topics(config)
    producer = kafka.producer(config.brokers)
    tasks = []
    try:
        await producer.start()
        components = {
            "digest": lambda: digest_loop(DigestRepository(repository.pool)),
            "publisher": lambda: publish_outbox(repository, producer, config),
            "consumer": lambda: consume_commands(repository, producer, config),
            "notifications": lambda: publish_notifications(
                repository, producer, config
            ),
        }
        if platforms:
            components["worker"] = lambda: worker_loop(repository, platforms)
        else:
            logger.info(
                "Dispatch worker disabled: platform adapters are not configured"
            )
        tasks = [
            asyncio.create_task(supervise(name, factory), name=f"applications-{name}")
            for name, factory in components.items()
        ]
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await producer.stop()
