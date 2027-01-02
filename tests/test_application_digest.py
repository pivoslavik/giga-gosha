import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import asyncpg
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer

from packages.applications.models import (
    ApplicationMode,
    CreateApplicationRequest,
    DispatchRequest,
    PlatformResult,
)
from packages.applications.repository import ApplicationsRepository
from services.bot.features.applications.client import ApplicationsClient
from services.bot.features.notifications.repository import NotificationsRepository
from services.bot.features.notifications.service import accept_message, ensure_dlq_topic
from services.browser.applications.habr import HabrBrowserApplication
from services.browser.applications.hh import HHBrowserApplication
from services.integration.applications.api import ApplicationsApi
from services.integration.applications.broker import publish_notifications_once
from services.integration.applications.config import DispatchConfig
from services.integration.applications.digest import APP_TIMEZONE, HOUR, process_hour
from services.integration.applications.digest_repository import DigestRepository
from services.migrations.runner import migrate_up

DSN = os.getenv("TEST_DATABASE_URL")
BROKERS = os.getenv("TEST_KAFKA_BROKERS")
NOW = datetime(2027, 1, 2, 0, tzinfo=APP_TIMEZONE)


@pytest.mark.parametrize("adapter", [HHBrowserApplication, HabrBrowserApplication])
@pytest.mark.parametrize("letter", ["Hello", None])
@pytest.mark.parametrize("previous", [True, False])
def test_browser_distinguishes_previous_confirmation(adapter, previous, letter):
    async def check():
        page = MagicMock()
        engine = adapter(
            page,
            SimpleNamespace(
                vacancy_id="42", use_default_resume=True, cover_letter=letter
            ),
        )
        page.url = engine.url
        engine.attach_letter = AsyncMock(return_value=True)
        button = page.get_by_role.return_value.first
        button.click = AsyncMock()
        visible = AsyncMock(
            side_effect=lambda: previous or button.click.await_count > 0
        )
        page.get_by_text.return_value.first.is_visible = visible
        button.is_visible = visible
        engine.obstacle = AsyncMock(return_value=None)
        result = await engine.send()
        assert result.status == "sent"
        assert result.submitted_by_worker == (not previous)
        assert button.click.await_count == int(not previous)
        if letter is None:
            engine.attach_letter.assert_not_awaited()
            assert result.reason is None

    asyncio.run(check())


@asynccontextmanager
async def database():
    if not DSN:
        pytest.skip("requires TEST_DATABASE_URL")
    schema = "digest_" + uuid4().hex
    async with asyncpg.create_pool(
        DSN, min_size=1, max_size=3, server_settings={"search_path": schema}
    ) as pool:
        await pool.execute(f"CREATE SCHEMA {schema}")
        try:
            async with pool.acquire() as db:
                await migrate_up(
                    db,
                    Path(__file__).resolve().parents[1] / "infra/postgres/migrations",
                )
            yield pool
        finally:
            await pool.execute(f"DROP SCHEMA {schema} CASCADE")


async def register(pool, number, owner=777):
    key = f"hh:{number}"
    await pool.execute(
        """INSERT INTO vacancies (vacancy_id, source, external_id, url, title, responsibilities)
        VALUES ($1,'hh',$2,$3,$4,'APIs')""",
        key,
        str(number),
        f"https://hh.ru/vacancy/{number}",
        f"Backend {number}",
    )
    result = await ApplicationsRepository(pool).create_from_match(
        CreateApplicationRequest(
            telegram_id=owner,
            candidate=dict(source="hh", vacancy_id=key, resume_id="r"),
        )
    )
    return result.application_id


def test_dispatch_and_handoff():
    async def check():
        async with database() as pool:
            repo = ApplicationsRepository(pool)
            api = ApplicationsApi(repo, lambda _: None, dispatch_enabled=True)
            app = web.Application()
            app.router.add_post("/applications/{application_id}/dispatch", api.dispatch)
            async with TestClient(TestServer(app)) as http:
                client = ApplicationsClient(
                    http.session, str(http.make_url("/")), "test"
                )
                for i, (mode, submitted, handoff, expected) in enumerate(
                    [
                        ("auto", True, False, "auto"),
                        ("manual", True, False, "manual"),
                        ("auto", False, False, None),
                        (None, True, False, None),
                        ("auto", False, True, "manual"),
                    ],
                    1,
                ):
                    app_id = await register(pool, i)
                    request = DispatchRequest(
                        telegram_id=777, dispatch_id=uuid4(), mode=mode
                    )
                    await client.dispatch(app_id, request)
                    await client.dispatch(
                        app_id,
                        request.model_copy(update={"mode": ApplicationMode.MANUAL}),
                    )
                    [command] = await repo.pending_outbox()
                    await repo.mark_published(command.dispatch_id)
                    assert await repo.accept(command)
                    assert await repo.accept(command)
                    attempt = await repo.claim_next()
                    assert await repo.mark_call_started(attempt)
                    result = PlatformResult(
                        status="sent", submitted_by_worker=submitted, sent_at=NOW
                    )
                    if handoff:
                        assert await repo.finish(
                            attempt, PlatformResult(status="awaiting_user")
                        )
                        assert await repo.confirm_handoff(
                            attempt.application, attempt.dispatch_id, result
                        )
                    else:
                        assert await repo.finish(attempt, result)
                    await client.dispatch(app_id, request)
                    assert not await repo.pending_outbox()
                    assert (
                        await pool.fetchval(
                            "SELECT mode FROM applications WHERE application_id=$1",
                            app_id,
                        )
                        == expected
                    )

    asyncio.run(check())


async def record(pool, i, sent_at, owner=777, mode="auto", status="sent"):
    app_id = await register(pool, i, owner)
    await pool.execute(
        "UPDATE applications SET status=$2,mode=$3,sent_at=$4 WHERE application_id=$1",
        app_id,
        status,
        mode,
        sent_at,
    )


def test_closed_hours_recovery_filters_and_concurrent_restart():
    async def check():
        async with database() as pool:
            repo = DigestRepository(pool)
            pending = ApplicationsRepository(pool).pending_notifications
            await process_hour(repo, NOW - 2 * HOUR)
            assert not await pending()
            await record(pool, 1, NOW - HOUR + timedelta(seconds=30))
            await record(pool, 2, NOW - HOUR)
            await record(pool, 3, NOW - HOUR, 888)
            await record(pool, 4, NOW)
            await record(pool, 5, NOW - HOUR, mode="manual")
            await record(pool, 6, NOW - HOUR, mode=None)
            await record(pool, 7, NOW - HOUR, status="rejected")
            await record(pool, 8, None)
            await record(pool, 9, NOW - HOUR, status="unknown")
            await process_hour(repo, NOW)
            assert not await pending()
            await asyncio.gather(process_hour(repo, NOW), process_hour(repo, NOW))
            events = await pending()
            assert len(events) == 2
            first, second = [e.payload for e in events]
            assert first.user_id != second.user_id
            assert "23:00–00:00 МСК" in first.text
            assert first.text.index("Backend 2") < first.text.index("Backend 1")
            assert (
                first.text.count("Backend") == 2
                and "https://hh.ru/vacancy/1" in first.text
            )
            assert "Backend 3" in second.text and second.text.count("Backend") == 1
            await pool.execute(
                "UPDATE application_digest_progress SET next_hour=$1", NOW - HOUR
            )
            await process_hour(repo, NOW)
            assert await pending() == events
            await process_hour(repo, NOW + HOUR)
            assert "Backend 4" in (await pending())[-1].payload.text

    asyncio.run(check())


@pytest.mark.skipif(not BROKERS, reason="requires TEST_KAFKA_BROKERS")
def test_digest_replay_after_kafka_ack():
    async def check():
        async with database() as pool:
            await record(pool, 1, NOW - HOUR)
            await process_hour(DigestRepository(pool), NOW)
            repo = ApplicationsRepository(pool)
            topic = "test.digest." + uuid4().hex
            config = DispatchConfig(notifications_topic=topic)
            await ensure_dlq_topic(BROKERS, topic)
            async with AIOKafkaProducer(bootstrap_servers=BROKERS) as producer:
                with patch.object(
                    repo, "mark_notification_published", side_effect=ConnectionError
                ):
                    with pytest.raises(ConnectionError):
                        await publish_notifications_once(repo, producer, config)
                assert await publish_notifications_once(repo, producer, config) == 1
                assert not await repo.pending_notifications()
            async with AIOKafkaConsumer(
                topic, bootstrap_servers=BROKERS, auto_offset_reset="earliest"
            ) as consumer:
                for _ in range(2):
                    message = await asyncio.wait_for(consumer.getone(), 10)
                    assert message.key == b"1"
                    await accept_message(NotificationsRepository(pool), message.value)
            assert (
                await pool.fetchval(
                    "SELECT count(*) FROM notifications WHERE kind='auto_apply_digest'"
                )
                == 1
            )

    asyncio.run(check())


def test_first_run_waits_for_confirmation_across_hour_boundary():
    async def check():
        async with database() as pool:
            repo = ApplicationsRepository(pool)
            digest = DigestRepository(pool)
            await record(pool, 1, NOW)
            app_id = await register(pool, 2)
            await repo.enqueue(app_id, mode=ApplicationMode.AUTO)
            [command] = await repo.pending_outbox()
            await repo.accept(command)
            attempt = await repo.claim_next()
            assert await repo.mark_call_started(attempt)
            confirmed = NOW - timedelta(seconds=1)
            await pool.execute(
                "UPDATE application_attempts SET platform_call_started_at=$1",
                confirmed - timedelta(seconds=2),
            )
            assert await process_hour(digest, NOW) == NOW + timedelta(seconds=5)
            assert not await repo.pending_notifications()
            assert await repo.finish(
                attempt,
                PlatformResult(
                    status="sent", submitted_by_worker=True, sent_at=confirmed
                ),
            )
            await process_hour(digest, NOW + timedelta(seconds=5))
            [event] = await repo.pending_notifications()
            assert "Backend 2" in event.payload.text
            assert "Backend 1" not in event.payload.text

    asyncio.run(check())
