import asyncio
import os
from pathlib import Path
from uuid import uuid4

import asyncpg
import pytest

from packages.platforms import PlatformSource
from services.bot.backend.resumes.repository import ResumeRepository
from services.bot.backend.resumes.service import ResumeService
from services.bot.features.resumes.presentation import resumes_keyboard
from services.migrations.runner import migrate_up


def test_reuse_only_own_active_resume_without_overwriting_other_slot():
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires TEST_DATABASE_URL")

    async def check():
        schema = "reuse_" + uuid4().hex
        async with asyncpg.create_pool(
            dsn, min_size=1, max_size=2, server_settings={"search_path": schema}
        ) as pool:
            await pool.execute(f"CREATE SCHEMA {schema}")
            try:
                async with pool.acquire() as db:
                    await migrate_up(
                        db,
                        Path(__file__).resolve().parents[1]
                        / "infra/postgres/migrations",
                    )
                await pool.execute("""
                    INSERT INTO users (telegram_id) VALUES (10),(20);
                    INSERT INTO resume(resume_id,title,text,external_resume_id)
                    VALUES ('a','Go','Go backend','hh-only'),('old','Java','Java',NULL);
                    INSERT INTO resume_to_user(resume_id,user_id,source,is_active)
                    VALUES ('a',1,'hh',true),('old',1,'hh',false);
                """)
                service = ResumeService(ResumeRepository(pool), None)
                target = PlatformSource.HABR
                keyboard = resumes_keyboard(await service.list_for_user(1))
                assert any(
                    b.callback_data == "resumes:reuse:habr:a"
                    for row in keyboard.inline_keyboard
                    for b in row
                )
                assert not await service.reuse(2, "a", target)
                assert not await service.reuse(1, "old", target)
                results = await asyncio.gather(
                    service.reuse(1, "a", target), service.reuse(1, "a", target)
                )
                assert sorted(results) == [False, True]
                row = await pool.fetchrow("""
                    SELECT text, external_resume_id FROM resume JOIN resume_to_user USING(resume_id)
                    WHERE user_id=1 AND source='habr' AND is_active
                """)
                assert tuple(row) == ("Go backend", None)
                assert await pool.fetchval("SELECT count(*) FROM resume") == 3
            finally:
                await pool.execute(f"DROP SCHEMA {schema} CASCADE")

    asyncio.run(check())
