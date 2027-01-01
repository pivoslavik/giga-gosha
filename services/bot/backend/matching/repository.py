from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg

from packages.matching import Requested, Result
from packages.platforms import PlatformSource


class MatchingRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def users(self):
        return await self.pool.fetch("""
            SELECT s.user_id FROM user_settings s
            WHERE cardinality(s.specializations)>0 AND EXISTS (
                SELECT 1 FROM resume_to_user l WHERE l.user_id=s.user_id AND l.is_active
            )
            ORDER BY s.user_id
        """)

    @asynccontextmanager
    async def locked(self, user_id: int):
        async with self.pool.acquire() as db, db.transaction():
            revision = await db.fetchval(
                "SELECT settings_revision FROM user_settings WHERE user_id=$1 AND cardinality(specializations)>0 FOR UPDATE",
                user_id,
            )
            if revision is None:
                yield None
                return
            # Serialize the snapshot with ResumeRepository.replace, including empty slots.
            for source in PlatformSource:
                await db.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                    f"{user_id}:{source.value}",
                )
            slots = {source: None for source in PlatformSource}
            rows = await db.fetch(
                "SELECT source, resume_id FROM resume_to_user WHERE user_id=$1 AND is_active",
                user_id,
            )
            slots.update({row["source"]: row["resume_id"] for row in rows})
            state = await db.fetchrow(
                "SELECT * FROM matching_state WHERE user_id=$1 FOR UPDATE", user_id
            )
            yield db, revision, slots, state

    async def reserve(self, db, event: Requested):
        await db.execute(
            """
            INSERT INTO matching_state (user_id,last_requested_at,pending_job_id,pending_job_payload)
            VALUES ($1,$2,$3,$4)
            ON CONFLICT (user_id) DO UPDATE SET last_requested_at=excluded.last_requested_at,
                pending_job_id=excluded.pending_job_id, pending_job_payload=excluded.pending_job_payload,
                pending_job_published_at=NULL
        """,
            int(event.payload.user_id),
            event.occurred_at,
            event.payload.job_id,
            event.model_dump_json(by_alias=True),
        )

    async def mark_published(self, job_id: str):
        await self.pool.execute(
            """
            UPDATE matching_state SET pending_job_published_at=clock_timestamp()
            WHERE pending_job_id=$1 AND pending_job_published_at IS NULL
        """,
            job_id,
        )

    async def clear(self, db, job_id: str):
        await db.execute(
            """
            UPDATE matching_state SET pending_job_id=NULL, pending_job_payload=NULL,
                pending_job_published_at=NULL, last_requested_at=NULL
            WHERE pending_job_id=$1
        """,
            job_id,
        )

    async def accept(self, db, result: Result):
        if result.items:
            await db.executemany(
                """
                INSERT INTO applications AS a (
                    application_id,user_id,source,vacancy_id,vacancy_revision,resume_id,score,matching_job_id
                )
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
                ON CONFLICT (user_id,vacancy_id) DO UPDATE SET
                    resume_id=excluded.resume_id, score=excluded.score,
                    vacancy_revision=excluded.vacancy_revision, matching_job_id=excluded.matching_job_id
                WHERE a.matching_job_id IS NOT NULL AND a.status='ready'
                  AND a.vacancy_revision <= excluded.vacancy_revision
                  AND a.cover_letter IS NULL AND a.questions='[]' AND a.answers='{}'
                  AND NOT EXISTS (SELECT 1 FROM application_attempts t WHERE t.application_id=a.application_id)
            """,
                [
                    (
                        uuid4(),
                        int(result.user_id),
                        item.source,
                        item.vacancy_id,
                        item.vacancy_revision,
                        item.resume_id,
                        item.score,
                        result.job_id,
                    )
                    for item in result.items
                ],
            )
        await db.execute(
            """
            UPDATE matching_state SET index_cursor=$2, settings_revision=$3,
                resume_ids_by_source=pending_job_payload->'payload'->'resumeIdsBySource',
                pending_job_id=NULL, pending_job_payload=NULL, pending_job_published_at=NULL
            WHERE pending_job_id=$1
        """,
            result.job_id,
            result.index_cursor,
            result.settings_revision,
        )
