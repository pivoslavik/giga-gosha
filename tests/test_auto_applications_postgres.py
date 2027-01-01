import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest

from packages.applications.models import CreateApplicationRequest
from packages.applications.repository import ApplicationsRepository
from services.bot.backend.applications.repository import AutoApplicationsRepository
from services.migrations.runner import migrate_up

MIGRATIONS = Path(__file__).resolve().parents[1] / "infra/postgres/migrations"
DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="requires TEST_DATABASE_URL")


@asynccontextmanager
async def database():
    schema = "auto_applications_test_" + uuid4().hex
    async with asyncpg.create_pool(
        DSN, min_size=1, max_size=2, server_settings={"search_path": schema}
    ) as pool:
        await pool.execute(f"CREATE SCHEMA {schema}")
        try:
            async with pool.acquire() as db:
                await migrate_up(db, MIGRATIONS)
            yield pool
        finally:
            await pool.execute(f"DROP SCHEMA {schema} CASCADE")


def request(telegram_id, vacancy_id):
    return CreateApplicationRequest(
        telegram_id=telegram_id,
        candidate={"source": "hh", "vacancy_id": vacancy_id, "resume_id": "r"},
    )


def test_registration_is_idempotent_after_migrations():
    async def check():
        async with database() as pool:
            repo = ApplicationsRepository(pool)
            first = await repo.create_from_match(request(777, "hh:123"))
            repeat = await repo.create_from_match(request(777, "123"))
            assert first.created and not repeat.created
            assert first.application_id == repeat.application_id
            assert (
                await pool.fetchval("SELECT vacancy_id FROM applications") == "hh:123"
            )
            assert await pool.fetchval("SELECT mode IS NULL FROM applications")
            assert (
                await pool.fetchval("SELECT enum_range(NULL::application_mode)::text")
                == "{auto,manual}"
            )

    asyncio.run(check())


def test_history_filters_by_owner_and_confirmation_and_paginates():
    async def check():
        async with database() as pool:
            history = AutoApplicationsRepository(pool)
            repo = ApplicationsRepository(pool)
            assert not (await history.list_confirmed_auto(777)).items
            older = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
            newer = datetime(2026, 12, 20, 11, 0, tzinfo=timezone.utc)
            for external_id, owner, mode, status, sent_at in [
                ("1", 777, "auto", "sent", older),
                ("2", 777, "auto", "sent", newer),
                ("3", 777, "manual", "sent", newer),
                ("4", 777, None, "sent", newer),
                ("5", 777, "auto", "rejected", newer),
                ("6", 777, "auto", "sent", None),
                ("7", 888, "auto", "sent", newer),
            ]:
                await pool.execute(
                    """INSERT INTO vacancies
                    (vacancy_id, source, external_id, url, title, responsibilities)
                    VALUES ($1, 'hh', $2, $3, $4, 'Build APIs')""",
                    f"hh:{external_id}",
                    external_id,
                    f"https://hh.ru/vacancy/{external_id}",
                    f"Backend {external_id}",
                )
                result = await repo.create_from_match(request(owner, external_id))
                await pool.execute(
                    """UPDATE applications SET mode=$2, status=$3, sent_at=$4
                    WHERE application_id=$1""",
                    result.application_id,
                    mode,
                    status,
                    sent_at,
                )

            first = await history.list_confirmed_auto(777, page_size=1)
            second = await history.list_confirmed_auto(777, offset=1, page_size=1)
            assert first.has_more and not second.has_more
            assert [item.title for item in first.items + second.items] == [
                "Backend 2",
                "Backend 1",
            ]
            assert first.items[0].sent_at == newer
            assert str(first.items[0].url) == "https://hh.ru/vacancy/2"
            other = await history.list_confirmed_auto(888)
            assert [item.title for item in other.items] == ["Backend 7"]

    asyncio.run(check())
