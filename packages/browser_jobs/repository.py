import hashlib
import uuid

import asyncpg

from .models import JobRequest


def capability_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class JobsRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def application_session(self, user_id, source):
        return await self.one(
            """SELECT id, attempt, user_id, source FROM browser_jobs
            WHERE user_id = $1 AND source = $2 AND status = 'ready'
                AND kind IN ('login', 'restore') AND NOT cancel_requested
                AND lease_until > clock_timestamp()
            ORDER BY created_at DESC LIMIT 1""",
            user_id,
            source.value,
        )

    async def restore_for_application(self, user_id, source):
        # Reuse the owner's account menu. Never invent a Telegram recipient or
        # start a login without a saved, account-scoped snapshot.
        return await self.one(
            """INSERT INTO browser_jobs(id,user_id,source,kind,message_id)
            SELECT $3,u.id,$2,'restore',previous.message_id
            FROM users u
            JOIN external_sessions s ON s.user_id=u.id AND s.source=$2
            CROSS JOIN LATERAL (
                SELECT message_id FROM browser_jobs
                WHERE user_id=u.id AND source=$2 ORDER BY created_at DESC LIMIT 1
            ) previous
            WHERE u.id=$1
            ON CONFLICT DO NOTHING
            RETURNING id,kind""",
            user_id,
            source.value,
            uuid.uuid4(),
        )

    async def one(self, query, *args):
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(query, *args)
        return dict(row) if row else None

    async def create(self, request: JobRequest):
        return await self.one(
            """
            WITH actor AS (
                INSERT INTO users (telegram_id) VALUES ($1)
                ON CONFLICT (telegram_id) DO UPDATE SET telegram_id = EXCLUDED.telegram_id
                RETURNING id
            )
            INSERT INTO browser_jobs (id, user_id, source, kind, message_id)
            SELECT $2, id, $3, $4, $5 FROM actor
            ON CONFLICT (user_id, source) WHERE status IN ('queued', 'starting', 'ready')
            DO UPDATE SET
                message_id = EXCLUDED.message_id,
                revision = browser_jobs.revision + 1,
                updated_at = clock_timestamp()
            RETURNING *
        """,
            request.telegram_id,
            uuid.uuid4(),
            request.source.value,
            request.kind,
            request.message_id,
        )

    async def owned(self, job_id, telegram_id):
        return await self.one(
            """SELECT j.*, u.telegram_id FROM browser_jobs j
            JOIN users u ON u.id = j.user_id WHERE j.id = $1 AND u.telegram_id = $2""",
            job_id,
            telegram_id,
        )

    async def active_for_menu(self, telegram_id, message_id):
        return await self.one(
            """SELECT j.* FROM browser_jobs j JOIN users u ON u.id = j.user_id
            WHERE u.telegram_id = $1 AND j.message_id = $2
            AND j.status IN ('queued', 'starting', 'ready')""",
            telegram_id,
            message_id,
        )

    async def cancel(self, job_id, telegram_id):
        await self.one(
            """UPDATE browser_jobs j SET
            cancel_requested = TRUE,
            status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
            ready_url = NULL, revision = revision + 1, updated_at = clock_timestamp()
            FROM users u WHERE j.user_id = u.id AND u.telegram_id = $2 AND j.id = $1
            AND j.status IN ('queued', 'starting', 'ready') AND NOT j.cancel_requested
            RETURNING j.id""",
            job_id,
            telegram_id,
        )
        return await self.owned(job_id, telegram_id)

    async def notifications(self):
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""SELECT j.*, u.telegram_id FROM browser_jobs j
                JOIN users u ON u.id = j.user_id WHERE j.notified_revision < j.revision
                ORDER BY j.updated_at LIMIT 100""")
        return [dict(row) for row in rows]

    async def acknowledge(self, job_id, revision):
        await self.one(
            """UPDATE browser_jobs SET
            notified_revision = GREATEST(notified_revision, LEAST($2::integer, browser_jobs.revision))
            WHERE id = $1 RETURNING id""",
            job_id,
            revision,
        )

    async def active(self, worker_id):
        return await self.one(
            """SELECT * FROM browser_jobs WHERE worker_id = $1
            AND status IN ('starting', 'ready')""",
            worker_id,
        )

    async def claim(self, worker_id, capability):
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", worker_id
                )
                if await conn.fetchval(
                    """SELECT EXISTS(SELECT 1 FROM browser_jobs
                    WHERE worker_id = $1 AND status IN ('starting', 'ready'))""",
                    worker_id,
                ):
                    return None
                row = await conn.fetchrow(
                    """UPDATE browser_jobs SET status = 'starting',
                    worker_id = $1, attempt = $2, capability_hash = $3,
                    lease_until = clock_timestamp() + INTERVAL '30 seconds',
                    revision = revision + 1, updated_at = clock_timestamp()
                    WHERE id = (SELECT id FROM browser_jobs WHERE status = 'queued'
                        AND NOT cancel_requested ORDER BY
                        CASE WHEN kind = 'check_auth' AND created_at < clock_timestamp() - INTERVAL '5 minutes' THEN 0
                             WHEN kind IN ('login', 'restore', 'delete') THEN 1 ELSE 2 END,
                        created_at FOR UPDATE SKIP LOCKED LIMIT 1)
                    RETURNING *""",
                    worker_id,
                    uuid.uuid4(),
                    capability_hash(capability),
                )
        return dict(row) if row else None

    async def renew(self, job):
        return await self.one(
            """UPDATE browser_jobs SET
            lease_until = clock_timestamp() + INTERVAL '30 seconds'
            WHERE id = $1 AND attempt = $2 AND status IN ('starting', 'ready')
            AND NOT cancel_requested AND lease_until > clock_timestamp() RETURNING id""",
            job["id"],
            job["attempt"],
        )

    async def ready(self, job, url, can_save):
        await self.one(
            """UPDATE browser_jobs SET status = 'ready', ready_url = $3,
            error_code = $4, revision = revision + 1, updated_at = clock_timestamp()
            WHERE id = $1 AND attempt = $2 AND status = 'starting'
            AND NOT cancel_requested AND lease_until > clock_timestamp() RETURNING id""",
            job["id"],
            job["attempt"],
            url,
            None if can_save else "auth_probe_missing",
        )

    async def finish(self, job, status, error_code=None):
        await self.one(
            """UPDATE browser_jobs SET status = $3, ready_url = NULL,
            error_code = $4, revision = revision + 1, updated_at = clock_timestamp()
            WHERE id = $1 AND attempt = $2 AND status IN ('starting', 'ready') RETURNING id""",
            job["id"],
            job["attempt"],
            status,
            error_code,
        )

    async def reap(self):
        async with self.pool.acquire() as conn:
            await conn.execute("""UPDATE browser_jobs SET
                status = CASE WHEN status = 'queued' THEN 'expired' ELSE 'interrupted' END,
                ready_url = NULL, revision = revision + 1, updated_at = clock_timestamp()
                WHERE id IN (SELECT id FROM browser_jobs WHERE
                    (status = 'queued' AND created_at < clock_timestamp() - INTERVAL '1 hour')
                    OR (status IN ('starting', 'ready') AND lease_until < clock_timestamp())
                    FOR UPDATE SKIP LOCKED)""")

    @staticmethod
    async def fence(conn, job_id, attempt, capability):
        row = await conn.fetchrow(
            """SELECT *, EXTRACT(EPOCH FROM (lease_until - clock_timestamp())) AS remaining
            FROM browser_jobs WHERE id = $1 AND attempt = $2 AND capability_hash = $3
            AND status IN ('starting', 'ready') AND NOT cancel_requested
            AND lease_until > clock_timestamp() FOR UPDATE""",
            job_id,
            attempt,
            capability_hash(capability),
        )
        return dict(row) if row else None
