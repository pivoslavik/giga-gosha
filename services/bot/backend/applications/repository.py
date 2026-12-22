import asyncpg

from services.bot.backend.applications.models import (
    AutoApplicationSummary,
    AutoApplicationsPage,
)


class AutoApplicationsRepository:
    """Read-only access to confirmed automatic applications for one Telegram user."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    async def list_confirmed_auto(
        self,
        telegram_id: int,
        *,
        offset: int = 0,
        page_size: int = 10,
    ) -> AutoApplicationsPage:
        if telegram_id <= 0:
            raise ValueError("telegram_id must be positive")
        if offset < 0:
            raise ValueError("offset must not be negative")
        if not 1 <= page_size <= 20:
            raise ValueError("page_size must be between 1 and 20")

        async with self.pool.acquire() as connection:
            rows = await connection.fetch(
                """
                SELECT
                    a.application_id,
                    v.title,
                    a.source::text AS source,
                    v.url,
                    a.sent_at
                FROM applications AS a
                JOIN users AS u ON u.id = a.user_id
                JOIN vacancies AS v ON v.vacancy_id = a.vacancy_id
                WHERE u.telegram_id = $1
                  AND a.status = 'sent'
                  AND a.mode = 'auto'
                  AND a.sent_at IS NOT NULL
                ORDER BY a.sent_at DESC, a.application_id DESC
                LIMIT $2 OFFSET $3
                """,
                telegram_id,
                page_size + 1,
                offset,
            )

        visible_rows = rows[:page_size]
        return AutoApplicationsPage(
            items=[
                AutoApplicationSummary.model_validate(dict(row))
                for row in visible_rows
            ],
            has_more=len(rows) > page_size,
            offset=offset,
            page_size=page_size,
        )
