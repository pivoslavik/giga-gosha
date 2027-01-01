import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest

from packages.applications.models import CreateApplicationRequest
from packages.applications.repository import ApplicationsRepository, DispatchNotAllowed
from services.migrations.runner import migrate_up

MIGRATIONS = Path(__file__).resolve().parents[1] / "infra/postgres/migrations"
DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="requires TEST_DATABASE_URL")


@asynccontextmanager
async def database():
    schema = "parser_test_" + uuid4().hex
    async with asyncpg.create_pool(
        DSN, min_size=1, max_size=3, server_settings={"search_path": schema}
    ) as pool:
        await pool.execute(f"CREATE SCHEMA {schema}")
        try:
            yield pool
        finally:
            await pool.execute(f"DROP SCHEMA {schema} CASCADE")


async def install_legacy(pool, version):
    for path in sorted(MIGRATIONS.glob("*.up.sql")):
        if int(path.name[:6]) <= version:
            await pool.execute(path.read_text())


@pytest.mark.parametrize("version", [6, 8])
def test_upgrade_existing_volume_preserves_sent_application_and_history(version):
    async def check():
        async with database() as pool:
            await install_legacy(pool, version)
            await pool.execute("INSERT INTO users(telegram_id) VALUES(42)")
            sent, other, dispatch = uuid4(), uuid4(), uuid4()
            await pool.execute(
                """INSERT INTO applications
                (application_id, user_id, source, vacancy_id, resume_id, status)
                VALUES ($1,1,'hh','123','r','sent'),($2,1,'hh','hh:123','r','queued')""",
                sent,
                other,
            )
            await pool.execute(
                "INSERT INTO application_attempts(dispatch_id,application_id,received_at) VALUES($1,$2,now())",
                dispatch,
                other,
            )
            await pool.execute(
                "INSERT INTO application_outbox(dispatch_id) VALUES($1)", dispatch
            )
            async with pool.acquire() as db:
                applied = await migrate_up(db, MIGRATIONS)
                assert applied[0] == f"{version+1:06d}"
                assert await migrate_up(db, MIGRATIONS) == []
            repo = ApplicationsRepository(pool)
            result = await repo.create_from_match(
                CreateApplicationRequest(
                    telegram_id=42,
                    candidate={"source": "hh", "vacancy_id": "123", "resume_id": "r2"},
                )
            )
            assert (
                not result.created
                and result.application_id == sent
                and result.status == "sent"
            )
            assert (
                await pool.fetchval(
                    "SELECT application_id FROM application_attempts WHERE dispatch_id=$1",
                    dispatch,
                )
                == other
            )
            assert (
                await pool.fetchval(
                    "SELECT duplicate_of FROM applications WHERE application_id=$1",
                    other,
                )
                == sent
            )
            assert not await repo.pending_outbox()
            assert await repo.claim_next() is None
            with pytest.raises(DispatchNotAllowed):
                await repo.enqueue(other, telegram_id=42)
            assert (
                await repo.enqueue(other, telegram_id=42, dispatch_id=dispatch)
                == dispatch
            )
            await pool.execute(
                "INSERT INTO resume(resume_id,title,text) VALUES ('1','A','a'),('2','B','b')"
            )
            await pool.execute(
                "INSERT INTO resume_to_user(resume_id,user_id,source) VALUES ('1',1,'hh')"
            )
            with pytest.raises(asyncpg.UniqueViolationError):
                await pool.execute(
                    "INSERT INTO resume_to_user(resume_id,user_id,source) VALUES ('2',1,'hh')"
                )
            await pool.execute("UPDATE resume_to_user SET is_active=false")
            await pool.execute(
                "INSERT INTO resume_to_user(resume_id,user_id,source) VALUES ('2',1,'hh')"
            )

    asyncio.run(check())


def test_reject_partial_legacy_schema():
    async def check():
        async with database() as pool:
            await install_legacy(pool, 6)
            await pool.execute(
                "ALTER TABLE users DROP CONSTRAINT users_telegram_id_key"
            )
            async with pool.acquire() as db:
                with pytest.raises(ValueError, match="Unrecognized legacy schema"):
                    await migrate_up(db, MIGRATIONS)
            assert not await pool.fetchval(
                "SELECT EXISTS(SELECT FROM schema_migrations)"
            )

    asyncio.run(check())
