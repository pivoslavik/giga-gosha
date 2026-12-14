from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from asyncpg import Pool

from packages.platforms import PlatformSource
from packages.vacancies import MatchingVacancyEvent, Vacancy
from .config import ParserConfig
from .providers import HabrProvider, HHProvider

logger = logging.getLogger(__name__)

SPECIALIZATION_QUERIES = {
    "development": ("разработчик", "программист", "developer"),
    "testing": ("тестировщик", "QA engineer"),
    "analytics": ("системный аналитик", "аналитик данных"),
    "ml": ("ML engineer", "инженер машинного обучения"),
    "information_security": (
        "специалист по информационной безопасности",
    ),
    "support": ("специалист технической поддержки",),
    "design": ("UX/UI дизайнер",),
    "administration": ("системный администратор",),
    "management": ("менеджер проектов",),
    "top_management": ("руководитель разработки",),
    "marketing": ("интернет-маркетолог",),
    "content": ("контент-менеджер",),
    "sales": ("менеджер по продажам IT",),
    "hr": ("IT-рекрутер",),
}


async def search_queries(pool: Pool, fallback: list[str]) -> list[str]:
    async with pool.acquire() as connection:
        rows = await connection.fetch(
            """
            SELECT DISTINCT specs.value AS specialization
            FROM user_settings
            CROSS JOIN LATERAL unnest(specializations) AS specs(value)
            WHERE cardinality(specializations) > 0
            ORDER BY specs.value
            """
        )
    if not rows:
        return list(dict.fromkeys(query.strip() for query in fallback if query.strip()))
    queries = [
        query
        for row in rows
        for query in SPECIALIZATION_QUERIES.get(row["specialization"], ())
    ]
    normalized = list(dict.fromkeys(queries))
    return normalized or list(
        dict.fromkeys(query.strip() for query in fallback if query.strip())
    )


async def get_checkpoint(pool: Pool, source: PlatformSource, query: str) -> datetime:
    async with pool.acquire() as connection:
        checkpoint = await connection.fetchval(
            """
            SELECT last_checked_at
            FROM parser_checkpoints
            WHERE source = $1 AND query = $2
            """,
            source.value,
            query,
        )
    return checkpoint or datetime.now(timezone.utc) - timedelta(days=7)


async def get_known_vacancy_ids(pool: Pool, source: PlatformSource) -> set[str]:
    """Return IDs already stored so detail pages are fetched only once."""
    async with pool.acquire() as connection:
        rows = await connection.fetch(
            "SELECT vacancy_id FROM vacancies WHERE source = $1", source.value
        )
    return {row["vacancy_id"] for row in rows}


async def store_vacancies(pool: Pool, vacancies: list[Vacancy]) -> int:
    if not vacancies:
        return 0
    stored = 0
    async with pool.acquire() as connection:
        async with connection.transaction():
            for vacancy in vacancies:
                inserted = await connection.fetchval(
                    """
                    INSERT INTO vacancies (source, vacancy_id, payload, published_at)
                    VALUES ($1, $2, $3::jsonb, $4)
                    ON CONFLICT (source, vacancy_id) DO NOTHING
                    RETURNING TRUE
                    """,
                    vacancy.source.value,
                    vacancy.vacancy_id,
                    vacancy.model_dump_json(),
                    vacancy.published_at,
                )
                if not inserted:
                    await connection.execute(
                        """
                        UPDATE vacancies
                        SET payload = $3::jsonb,
                            published_at = COALESCE($4, published_at),
                            updated_at = clock_timestamp()
                        WHERE source = $1 AND vacancy_id = $2
                        """,
                        vacancy.source.value,
                        vacancy.vacancy_id,
                        vacancy.model_dump_json(),
                        vacancy.published_at,
                    )
                if inserted:
                    event = MatchingVacancyEvent(
                        event_id=uuid4(),
                        occurred_at=datetime.now(timezone.utc),
                        vacancy=vacancy,
                    )
                    await connection.execute(
                        """
                        INSERT INTO matching_outbox (
                            event_id, source, vacancy_id, payload
                        )
                        VALUES ($1, $2, $3, $4::jsonb)
                        ON CONFLICT (source, vacancy_id) DO NOTHING
                        """,
                        event.event_id,
                        vacancy.source.value,
                        vacancy.vacancy_id,
                        event.model_dump_json(),
                    )
                    stored += 1
    return stored


async def mark_checkpoint(
    pool: Pool, source: PlatformSource, query: str, checked_at: datetime
) -> None:
    async with pool.acquire() as connection:
        await connection.execute(
            """
            INSERT INTO parser_checkpoints (source, query, last_checked_at)
            VALUES ($1, $2, $3)
            ON CONFLICT (source, query) DO UPDATE SET
                last_checked_at = EXCLUDED.last_checked_at,
                updated_at = clock_timestamp()
            """,
            source.value,
            query,
            checked_at,
        )


async def collect_once(
    pool: Pool,
    hh: HHProvider,
    habr: HabrProvider,
    config: ParserConfig,
) -> dict[str, int]:
    queries = await search_queries(pool, config.search_queries)
    if not queries:
        logger.info(
            "Parser has no search queries; configure user specializations or "
            "PARSER_SEARCH_QUERIES"
        )
        return {source.value: 0 for source in PlatformSource}

    totals = {source.value: 0 for source in PlatformSource}
    checked_at = datetime.now(timezone.utc)
    for source, provider in (
        (PlatformSource.HH, hh),
        (PlatformSource.HABR, habr),
    ):
        known_ids = await get_known_vacancy_ids(pool, source)
        for query in queries:
            published_from = await get_checkpoint(pool, source, query)
            batch: list[Vacancy] = []
            try:
                async for vacancy in provider.search(
                    query,
                    published_from,
                    config.per_page,
                    config.max_pages,
                    known_ids=known_ids,
                ):
                    batch.append(
                        vacancy.model_copy(
                            update={"raw": {**vacancy.raw, "search_query": query}}
                        )
                    )
                totals[source.value] += await store_vacancies(pool, batch)
                await mark_checkpoint(pool, source, query, checked_at)
                logger.info(
                    "Parsed %s vacancies from %s for %r",
                    len(batch),
                    source.value,
                    query,
                )
            except Exception:
                logger.exception(
                    "Parser failed for source=%s query=%r; checkpoint was not advanced",
                    source.value,
                    query,
                )
    return totals
