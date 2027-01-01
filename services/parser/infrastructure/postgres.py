from __future__ import annotations

from datetime import datetime, timezone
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

    async def detail_checks(
        self, source: PlatformSource, external_ids: list[str]
    ) -> dict[str, datetime]:
        rows = await self.pool.fetch(
            """SELECT external_id, details_checked_at FROM vacancies
               WHERE source = $1 AND external_id = ANY($2::text[])
                 AND details_checked_at IS NOT NULL""",
            source.value,
            external_ids,
        )
        return {r["external_id"]: r["details_checked_at"] for r in rows}

    async def upsert_vacancy(
        self, vacancy: Vacancy, *, checked_at: datetime | None = None
    ) -> bool:
        # A single statement locks the vacancy, assigns a revision and records
        # the immutable snapshot. Updating the scan time alone creates no event.
        event_id = await self.pool.fetchval(
            """
            WITH saved AS (
                INSERT INTO vacancies AS v (
                    vacancy_id, source, external_id, url, title, responsibilities,
                    published_at, city, work_format, schedule, details_checked_at
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
                ON CONFLICT (source, external_id) DO UPDATE SET
                    url = EXCLUDED.url, title = EXCLUDED.title,
                    responsibilities = EXCLUDED.responsibilities,
                    published_at = EXCLUDED.published_at, city = EXCLUDED.city,
                    work_format = EXCLUDED.work_format, schedule = EXCLUDED.schedule,
                    details_checked_at = EXCLUDED.details_checked_at,
                    revision = v.revision + 1,
                    last_updated_at = clock_timestamp(), is_shipped = FALSE
                WHERE (v.url,v.title,v.responsibilities,v.published_at,v.city,v.work_format,v.schedule)
                    IS DISTINCT FROM
                    (EXCLUDED.url,EXCLUDED.title,EXCLUDED.responsibilities,EXCLUDED.published_at,
                     EXCLUDED.city,EXCLUDED.work_format,EXCLUDED.schedule)
                    AND (v.details_checked_at IS NULL OR v.details_checked_at <= EXCLUDED.details_checked_at)
                RETURNING *
            )
            INSERT INTO vacancy_outbox (
                event_id, vacancy_id, revision, occurred_at, url, title,
                responsibilities, published_at, city, work_format, schedule
            )
            SELECT $12, vacancy_id, revision, last_updated_at, url, title,
                   responsibilities, published_at, city, work_format, schedule FROM saved
            RETURNING event_id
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
            checked_at or datetime.now(timezone.utc),
            uuid4(),
        )
        if event_id is None:
            await self.pool.execute(
                """UPDATE vacancies SET details_checked_at = $2
                   WHERE vacancy_id = $1 AND
                     (details_checked_at IS NULL OR details_checked_at < $2)""",
                vacancy.vacancy_id,
                checked_at or datetime.now(timezone.utc),
            )
        return event_id is not None

    async def claim_vacancies(
        self, *, batch_size: int, lease_seconds: int
    ) -> tuple[UUID, list[dict[str, Any]]]:
        token = uuid4()
        rows = await self.pool.fetch(
            """
            WITH eligible AS (
                SELECT o.event_id FROM vacancy_outbox o
                WHERE o.published_to_kafka_at IS NULL AND o.publish_after <= now()
                  AND (o.lease_until IS NULL OR o.lease_until <= now())
                  AND NOT EXISTS (
                      SELECT FROM vacancy_outbox older WHERE older.vacancy_id = o.vacancy_id
                        AND older.revision < o.revision AND older.published_to_kafka_at IS NULL
                  )
                ORDER BY o.publish_after, o.occurred_at
                LIMIT $1 FOR UPDATE SKIP LOCKED
            )
            UPDATE vacancy_outbox o SET claim_token = $2,
                lease_until = now() + make_interval(secs => $3), attempts = attempts + 1
            FROM eligible e, vacancies v
            WHERE o.event_id = e.event_id AND v.vacancy_id = o.vacancy_id
            RETURNING o.vacancy_id, v.source, v.external_id, o.url, o.title,
                o.responsibilities, o.published_at, o.city, o.work_format,
                o.schedule, o.revision, o.event_id AS pending_event_id,
                o.occurred_at AS event_occurred_at
            """,
            batch_size,
            token,
            lease_seconds,
        )
        return token, [dict(row) for row in rows]

    async def mark_vacancy_shipped(
        self, vacancy_id: str, revision: int, claim_token: UUID
    ) -> bool:
        return await self.pool.fetchval(
            """
            WITH shipped AS (
                UPDATE vacancy_outbox SET published_to_kafka_at = clock_timestamp(),
                    claim_token = NULL, lease_until = NULL, last_error = NULL
                WHERE vacancy_id = $1 AND revision = $2 AND claim_token = $3
                RETURNING vacancy_id, revision
            ), current_revision AS (
                UPDATE vacancies SET is_shipped = TRUE
                FROM shipped s WHERE vacancies.vacancy_id = s.vacancy_id
                    AND vacancies.revision = s.revision
            )
            SELECT EXISTS (SELECT FROM shipped)
            """,
            vacancy_id,
            revision,
            claim_token,
        )

    async def mark_publish_failed(
        self,
        vacancy_id: str,
        revision: int,
        claim_token: UUID,
        error: str,
        retry_seconds: int,
    ) -> None:
        await self.pool.execute(
            """UPDATE vacancy_outbox SET claim_token = NULL, lease_until = NULL,
                   publish_after = now() + make_interval(secs => $4), last_error = $5
               WHERE vacancy_id = $1 AND revision = $2 AND claim_token = $3""",
            vacancy_id,
            revision,
            claim_token,
            retry_seconds,
            error[:1000],
        )
