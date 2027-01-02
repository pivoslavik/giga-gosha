import json
from uuid import uuid4

import asyncpg

from packages.matching import Completed, Initial, Job, Result


class MatchingRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def completed(self, job_id: str) -> bool:
        return bool(
            await self.pool.fetchval(
                "SELECT 1 FROM matching_results WHERE job_id=$1", job_id
            )
        )

    async def snapshot(self, job: Job, model: str):
        async with self.pool.acquire() as db, db.transaction(
            isolation="repeatable_read", readonly=True
        ):
            profile = await db.fetchrow(
                """
                SELECT user_id, settings_revision, specializations, city, willing_to_relocate, preferred_schedules
                FROM user_settings WHERE user_id::text=$1
            """,
                job.user_id,
            )
            if not profile:
                return None
            cursor = await db.fetchval("SELECT cursor FROM index_counter WHERE id")
            resumes = await db.fetch(
                """
                SELECT link.source, link.resume_id, r.text, e.embedding
                FROM resume_to_user link JOIN resume r USING(resume_id)
                LEFT JOIN resume_embeddings e ON e.resume_id=r.resume_id AND e.embedding_model=$2
                WHERE link.user_id=$1 AND link.is_active
            """,
                profile["user_id"],
                model,
            )
            selected = {
                source: rid
                for source, rid in job.resume_ids_by_source.items()
                if rid is not None
            }
            if profile["settings_revision"] != job.settings_revision or selected != {
                r["source"]: r["resume_id"] for r in resumes
            }:
                # The bot checks the same snapshot before accepting any result.
                return profile, cursor, [], []
            initial = isinstance(job.search, Initial)
            vacancies = await db.fetch(
                """
                SELECT vacancy_id, vacancy_revision, source, published_at, city, work_format, embedding_model, embedding
                FROM vacancy_index
                WHERE source = ANY($1::platform_source[]) AND specializations && $2::text[]
                  AND (schedule IS NULL OR cardinality($3::text[])=0 OR schedule=ANY($3))
                  AND (published_at >= $4::timestamptz OR index_cursor > $5::bigint)
            """,
                list(selected),
                profile["specializations"],
                profile["preferred_schedules"],
                job.search.published_from if initial else None,
                None if initial else job.search.after_index_cursor,
            )
            return profile, cursor, resumes, vacancies

    async def cache(self, resume_id: str, model: str, embedding: list[float]):
        await self.pool.execute(
            """
            INSERT INTO resume_embeddings (resume_id, embedding_model, embedding)
            SELECT resume_id, $2, $3 FROM resume WHERE resume_id=$1 FOR KEY SHARE
            ON CONFLICT (resume_id) DO UPDATE SET embedding_model=excluded.embedding_model, embedding=excluded.embedding
        """,
            resume_id,
            model,
            embedding,
        )

    async def save(self, result: Result):
        await self.pool.execute(
            """
            INSERT INTO matching_results(job_id,event_id,user_id,settings_revision,index_cursor,items)
            VALUES ($1,$2,$3,$4,$5,$6)
            ON CONFLICT (job_id) DO NOTHING
        """,
            result.job_id,
            uuid4(),
            int(result.user_id),
            result.settings_revision,
            result.index_cursor,
            json.dumps([item.model_dump(by_alias=True) for item in result.items]),
        )

    async def pending(self) -> list[Completed]:
        rows = await self.pool.fetch("""
            SELECT * FROM matching_results WHERE published_at IS NULL ORDER BY created_at LIMIT 20
        """)
        return [
            Completed(
                type="matching.completed",
                version=1,
                event_id=str(row["event_id"]),
                occurred_at=row["created_at"],
                payload=Result(
                    job_id=row["job_id"],
                    user_id=str(row["user_id"]),
                    settings_revision=row["settings_revision"],
                    index_cursor=row["index_cursor"],
                    items=json.loads(row["items"]),
                ),
            )
            for row in rows
        ]

    async def mark_published(self, job_id: str):
        await self.pool.execute(
            """
            UPDATE matching_results SET published_at=clock_timestamp()
            WHERE job_id=$1 AND published_at IS NULL
        """,
            job_id,
        )
