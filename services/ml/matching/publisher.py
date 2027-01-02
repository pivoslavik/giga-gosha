import asyncio

from packages.runtime import kafka
from .repository import MatchingRepository


async def publish_once(repository: MatchingRepository, producer, topic: str) -> int:
    events = await repository.pending()
    for event in events:
        await kafka.publish(producer, topic, event, event.payload.user_id)
        await repository.mark_published(event.payload.job_id)
    return len(events)


async def publish_results(repository: MatchingRepository, producer, topic: str):
    while True:
        if not await publish_once(repository, producer, topic):
            await asyncio.sleep(1)
