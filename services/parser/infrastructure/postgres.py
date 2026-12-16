from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy

if TYPE_CHECKING:
    from asyncpg import Pool


class ParserRepository:
    """Persistence boundary for parser checkpoints and the vacancy publish queue."""

    def __init__(self, pool: "Pool") -> None:
        self.pool = pool

    async def get_checkpoint(self, source: PlatformSource) -> datetime | None:
        async with self.pool.acquire() as connection:
            return await connection.fetchval(
                """
                SELECT last_successful_check_at
                FROM parser_checkpoints
                WHERE source = $1
                """,
                source.value,
            )

    async def save_checkpoint(
        self, source: PlatformSource, checked_at: datetime
    ) -> None:
        async with self.pool.acquire() as connection:
            await connection.execute(
                """
                INSERT INTO parser_checkpoints (source, last_successful_check_at)
                VALUES ($1, $2)
                ON CONFLICT (source) DO UPDATE SET
                    last_successful_check_at = GREATEST(
                        parser_checkpoints.last_successful_check_at,
                        EXCLUDED.last_successful_check_at
                    )
                """,
                source.value,
                checked_at,
            )

    async def upsert_vacancy(self, vacancy: Vacancy) -> bool:
        """Persist every seen item; increment revision only when fields changed."""
        async with self.pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                INSERT INTO vacancies (
                    vacancy_id, source, external_id, url, title,
                    responsibilities, published_at, city, work_format,
                    schedule, revision, last_updated_at, is_shipped,
                    publish_after, pending_event_id, event_occurred_at
                )
                VALUES (
                    $1, $2, $3, $4, $5, $6, $7, $8, $9, $10,
                    1, clock_timestamp(), FALSE, clock_timestamp(), $11, clock_timestamp()
                )
                ON CONFLICT (source, external_id) DO UPDATE SET
                    vacancy_id = EXCLUDED.vacancy_id,
                    url = EXCLUDED.url,
                    title = EXCLUDED.title,
                    responsibilities = EXCLUDED.responsibilities,
                    published_at = EXCLUDED.published_at,
                    city = EXCLUDED.city,
                    work_format = EXCLUDED.work_format,
                    schedule = EXCLUDED.schedule,
                    revision = vacancies.revision + 1,
                    last_updated_at = clock_timestamp(),
                    is_shipped = FALSE,
                    publish_after = clock_timestamp(),
                    pending_event_id = EXCLUDED.pending_event_id,
                    event_occurred_at = clock_timestamp(),
                    publish_claim_token = NULL,
                    publish_lease_until = NULL,
                    publish_attempts = 0,
                    last_publish_error = NULL
                WHERE (
                    vacancies.vacancy_id,
                    vacancies.url,
                    vacancies.title,
                    vacancies.responsibilities,
                    vacancies.published_at,
                    vacancies.city,
                    vacancies.work_format,
                    vacancies.schedule
                ) IS DISTINCT FROM (
                    EXCLUDED.vacancy_id,
                    EXCLUDED.url,
                    EXCLUDED.title,
                    EXCLUDED.responsibilities,
                    EXCLUDED.published_at,
                    EXCLUDED.city,
                    EXCLUDED.work_format,
                    EXCLUDED.schedule
                )
                RETURNING vacancy_id
                """,
                vacancy.vacancy_id,
                vacancy.source.value,
                vacancy.external_id,
                str(vacancy.url),
                vacancy.title,
                vacancy.responsibilities,
                vacancy.published_at,
                vacancy.city,
                vacancy.work_format,
                vacancy.schedule,
                uuid4(),
            )
        return row is not None

    async def claim_vacancies(
        self,
        *,
        batch_size: int,
        retry_interval_seconds: int,
        lease_seconds: int,
    ) -> tuple[UUID, list[dict[str, Any]]]:
        claim_token = uuid4()
        retry_interval = timedelta(seconds=retry_interval_seconds)
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                rows = await connection.fetch(
                    """
                    WITH eligible AS (
                        SELECT vacancy_id
                        FROM vacancies
                        WHERE (
                            is_shipped = FALSE
                            OR last_updated_at <= clock_timestamp() - $1
                        )
                          AND (
                              publish_after IS NULL
                              OR publish_after <= clock_timestamp()
                          )
                          AND (
                              publish_lease_until IS NULL
                              OR publish_lease_until < clock_timestamp()
                          )
                        ORDER BY is_shipped ASC, last_updated_at ASC, vacancy_id
                        FOR UPDATE SKIP LOCKED
                        LIMIT $2
                    )
                    UPDATE vacancies AS vacancy
                    SET publish_claim_token = $3,
                        publish_lease_until = clock_timestamp()
                            + make_interval(secs => $4),
                        publish_attempts = publish_attempts + 1
                    FROM eligible
                    WHERE vacancy.vacancy_id = eligible.vacancy_id
                    RETURNING vacancy.vacancy_id, vacancy.source,
                        vacancy.external_id, vacancy.url, vacancy.title,
                        vacancy.responsibilities, vacancy.published_at,
                        vacancy.city, vacancy.work_format, vacancy.schedule,
                        vacancy.revision, vacancy.pending_event_id,
                        vacancy.event_occurred_at
                    """,
                    retry_interval,
                    batch_size,
                    claim_token,
                    lease_seconds,
                )
        return claim_token, [dict(row) for row in rows]

    async def mark_vacancy_shipped(
        self, vacancy_id: str, revision: int, claim_token: UUID
    ) -> bool:
        async with self.pool.acquire() as connection:
            status = await connection.execute(
                """
                UPDATE vacancies
                SET is_shipped = TRUE,
                    last_updated_at = clock_timestamp(),
                    publish_claim_token = NULL,
                    publish_lease_until = NULL,
                    publish_after = NULL,
                    last_publish_error = NULL
                WHERE vacancy_id = $1
                  AND revision = $2
                  AND publish_claim_token = $3
                """,
                vacancy_id,
                revision,
                claim_token,
            )
        return status.endswith("1")

    async def mark_publish_failed(
        self,
        vacancy_id: str,
        revision: int,
        claim_token: UUID,
        error: str,
        retry_seconds: int,
    ) -> None:
        async with self.pool.acquire() as connection:
            await connection.execute(
                """
                UPDATE vacancies
                SET publish_claim_token = NULL,
                    publish_lease_until = NULL,
                    publish_after = clock_timestamp() + make_interval(secs => $4),
                    last_publish_error = $5
                WHERE vacancy_id = $1
                  AND revision = $2
                  AND publish_claim_token = $3
                """,
                vacancy_id,
                revision,
                claim_token,
                retry_seconds,
                error[:1000],
            )
