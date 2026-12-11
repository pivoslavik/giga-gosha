import asyncpg

from packages.platforms import PlatformSource
from services.bot.backend.resumes.models import ParsedResume, ResumeSummary


class ResumeRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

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
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    SELECT pg_advisory_xact_lock(
                        hashtextextended($1::text || ':' || $2::text, 0)
                    )
                    """,
                    user_id,
                    source.value,
                )
                previous_resume_id = await connection.fetchval(
                    """
                    SELECT resume_id
                    FROM resume_to_user
                    WHERE user_id = $1 AND source = $2::platform_source
                    FOR UPDATE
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
                    INSERT INTO resume_to_user (resume_id, user_id, source)
                    VALUES ($1, $2, $3::platform_source)
                    ON CONFLICT (user_id, source)
                    DO UPDATE SET resume_id = EXCLUDED.resume_id
                    """,
                    parsed.resume_id,
                    user_id,
                    source.value,
                )
                if previous_resume_id is not None:
                    await connection.execute(
                        "DELETE FROM resume WHERE resume_id = $1",
                        previous_resume_id,
                    )
