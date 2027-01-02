import asyncpg

from packages.platforms import PlatformSource
from services.bot.backend.resumes.models import ParsedResume, ResumeSummary


class ResumeRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    async def copy_to_empty_slot(
        self, user_id: int, resume_id: str, target: PlatformSource
    ) -> bool:
        async with self.pool.acquire() as db, db.transaction():
            # Use the same lock order as matching when reading both slots.
            for source in PlatformSource:
                await db.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
                    f"{user_id}:{source.value}",
                )
            copied = await db.fetchval(
                """
                WITH copied AS (
                    INSERT INTO resume (resume_id, title, text, last_position_title)
                    SELECT gen_random_uuid()::text, r.title, r.text, r.last_position_title
                    FROM resume r JOIN resume_to_user l USING (resume_id)
                    WHERE l.user_id=$1 AND l.resume_id=$2 AND l.is_active
                      AND l.source <> $3::platform_source AND NOT EXISTS (
                          SELECT 1 FROM resume_to_user
                          WHERE user_id=$1 AND source=$3 AND is_active
                      )
                    RETURNING resume_id
                )
                INSERT INTO resume_to_user (resume_id, user_id, source)
                SELECT resume_id, $1, $3 FROM copied RETURNING resume_id
                """,
                user_id,
                resume_id,
                target.value,
            )
            return copied is not None

    async def list_for_user(self, user_id: int) -> list[ResumeSummary]:
        async with self.pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT
                    resume.resume_id,
                    resume.title,
                    resume.last_position_title,
                    resume_to_user.source::text AS source
                FROM resume_to_user
                JOIN resume USING (resume_id)
                WHERE resume_to_user.user_id = $1
                  AND resume_to_user.is_active
                ORDER BY resume_to_user.source
                """,
                user_id,
            )
        return [ResumeSummary.model_validate(dict(row)) for row in rows]

    async def replace(
        self,
        user_id: int,
        source: PlatformSource,
        title: str,
        parsed: ParsedResume,
    ) -> None:
        lock_key = f"{str(user_id)}:{source.value}"
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    SELECT pg_advisory_xact_lock(hashtextextended($1, 0))
                    """,
                    lock_key,
                )
                await connection.execute(
                    """
                    UPDATE resume_to_user
                    SET is_active = FALSE
                    WHERE user_id = $1 AND source = $2::platform_source
                      AND is_active
                    """,
                    user_id,
                    source.value,
                )
                await connection.execute(
                    """
                    INSERT INTO resume (
                        resume_id,
                        title,
                        text,
                        last_position_title
                    )
                    VALUES ($1, $2, $3, $4)
                    """,
                    parsed.resume_id,
                    title,
                    parsed.text,
                    parsed.last_position_title,
                )
                await connection.execute(
                    """
                    INSERT INTO resume_to_user (resume_id, user_id, source, is_active)
                    VALUES ($1, $2, $3::platform_source, TRUE)
                    """,
                    parsed.resume_id,
                    user_id,
                    source.value,
                )
                # Keep old resume records and their owner links while queued or
                # unfinished applications can still need the parsed text.
                await connection.execute(
                    """
                    DELETE FROM resume_to_user AS link
                    WHERE link.user_id = $1
                      AND link.source = $2::platform_source
                      AND NOT link.is_active
                      AND NOT EXISTS (
                          SELECT 1
                          FROM applications AS application
                          WHERE application.resume_id = link.resume_id
                            AND application.status IN (
                                'ready', 'queued', 'sending',
                                'awaiting_user', 'unknown'
                            )
                      )
                    """,
                    user_id,
                    source.value,
                )
