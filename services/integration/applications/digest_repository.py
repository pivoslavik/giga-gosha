from datetime import datetime

import asyncpg

from packages.applications.notifications import Notification


class DigestRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def lock_progress(
        self, db: asyncpg.Connection, boundary: datetime
    ) -> datetime | None:
        start = await db.fetchval(
            "SELECT next_hour FROM application_digest_progress FOR UPDATE"
        )
        if start is not None:
            return start
        return await db.fetchval(
            """SELECT min(sent_at) FROM applications
            WHERE status='sent' AND mode='auto' AND duplicate_of IS NULL AND sent_at < $1""",
            boundary,
        )

    async def in_flight(self, db, end: datetime) -> bool:
        # A browser can confirm just before the boundary and return after it.
        return await db.fetchval(
            """SELECT EXISTS (
                SELECT 1 FROM application_attempts
                WHERE status='sending' AND platform_call_started_at < $1
                  AND lease_until > clock_timestamp()
            )""",
            end,
        )

    async def confirmed(self, db, start: datetime, end: datetime):
        return await db.fetch(
            """SELECT a.user_id, v.title, v.url
            FROM applications a JOIN vacancies v USING (vacancy_id)
            WHERE a.status='sent' AND a.mode='auto' AND a.duplicate_of IS NULL
              AND a.sent_at >= $1 AND a.sent_at < $2
            ORDER BY a.user_id, a.sent_at, a.application_id""",
            start,
            end,
        )

    async def enqueue(self, db, event: Notification):
        await db.execute(
            """INSERT INTO application_notification_outbox (event_id, payload)
            VALUES ($1, $2::jsonb) ON CONFLICT (event_id) DO NOTHING""",
            event.event_id,
            event.model_dump_json(by_alias=True),
        )

    async def advance(self, db, end: datetime):
        await db.execute("UPDATE application_digest_progress SET next_hour=$1", end)
