import asyncio
import os
from pathlib import Path

import asyncpg
import pytest


def test_full_auth_migration_chain_on_a_clean_postgres_database():
    dsn = os.getenv("MIGRATION_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("MIGRATION_TEST_POSTGRES_DSN is not configured")

    migration_dir = (
        Path(__file__).resolve().parents[1] / "infra" / "postgres" / "migrations"
    )
    migrations = sorted(migration_dir.glob("*.up.sql"))
    assert migrations

    async def run_migrations_and_check_schema():
        connection = await asyncpg.connect(dsn, timeout=10)
        try:
            assert await connection.fetchval(
                "SELECT to_regclass('public.users') IS NULL"
            ), "the migration test database must start empty"

            for migration in migrations:
                async with connection.transaction():
                    await connection.execute(
                        migration.read_text(encoding="utf-8")
                    )

            assert await connection.fetchval(
                "SELECT to_regclass('public.vacancies') IS NOT NULL"
            )
            assert await connection.fetchval(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM information_schema.columns
                    WHERE table_schema = 'public'
                      AND table_name = 'applications'
                      AND column_name = 'mode'
                      AND udt_name = 'application_mode'
                )
                """
            )
            enum_values = await connection.fetch(
                """
                SELECT e.enumlabel
                FROM pg_enum AS e
                JOIN pg_type AS t ON t.oid = e.enumtypid
                WHERE t.typname = 'application_mode'
                ORDER BY e.enumsortorder
                """
            )
            assert [row["enumlabel"] for row in enum_values] == ["auto", "manual"]
        finally:
            await connection.close()

    asyncio.run(run_migrations_and_check_schema())
