import asyncio
from datetime import UTC, datetime, timedelta
from itertools import groupby
from operator import itemgetter
from uuid import NAMESPACE_URL, uuid5

from packages.runtime.timezone import APP_TIMEZONE, TIMEZONE_LABEL
from packages.applications.notifications import DigestPayload, Notification

from .digest_repository import DigestRepository

HOUR = timedelta(hours=1)


def hour_start(value: datetime) -> datetime:
    return value.astimezone(APP_TIMEZONE).replace(minute=0, second=0, microsecond=0)


def shift_hour(value: datetime, hours: int) -> datetime:
    # Advance real hours across skipped or repeated local times.
    return (value.astimezone(UTC) + hours * HOUR).astimezone(APP_TIMEZONE)


def digest_event(user_id: int, start: datetime, rows, now: datetime) -> Notification:
    entries = [f"{i}. {row['title']}\n{row['url']}" for i, row in enumerate(rows, 1)]
    header = f"Автоотклики за {start:%d.%m.%Y}, {start:%H:%M}–{shift_hour(start, 1):%H:%M} {TIMEZONE_LABEL}"
    return Notification(
        eventId=uuid5(
            NAMESPACE_URL, f"giga-gosha:auto-apply-digest:{user_id}:{start.isoformat()}"
        ),
        occurredAt=now,
        payload=DigestPayload(
            userId=str(user_id),
            text="\n\n".join(
                [header, f"Отправлено откликов — {len(entries)}", *entries]
            ),
        ),
    )


async def process_hour(repository: DigestRepository, now: datetime) -> datetime:
    """Commit one closed hour and return the next wake-up time."""
    boundary = hour_start(now)
    async with repository.pool.acquire() as db, db.transaction():
        cursor = await repository.lock_progress(db, boundary)
        start = hour_start(cursor) if cursor else shift_hour(boundary, -1)
        end = shift_hour(start, 1)
        if end.timestamp() > boundary.timestamp():
            return end
        if await repository.in_flight(db, end):
            return now + timedelta(seconds=5)
        rows = await repository.confirmed(db, start, end)
        for user_id, items in groupby(rows, key=itemgetter("user_id")):
            await repository.enqueue(db, digest_event(user_id, start, items, now))
        await repository.advance(db, end)
        return shift_hour(end, 1)


async def digest_loop(repository: DigestRepository):
    while True:
        wake_at = await process_hour(repository, datetime.now(APP_TIMEZONE))
        await asyncio.sleep(max(0, wake_at.timestamp() - datetime.now(UTC).timestamp()))
