import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, time
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import asyncpg
import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition

from packages.applications.models import ApplicationAction, ClaimedAttempt
from packages.applications.notifications import action_notification
from services.bot.features.notifications import service
from services.bot.features.notifications.repository import (
    InvalidNotification,
    NotificationsRepository,
)
from services.migrations.runner import discover_migrations, migrate_down, migrate_up

MIGRATIONS = Path(__file__).resolve().parents[1] / "infra/postgres/migrations"
DSN = os.getenv("TEST_DATABASE_URL")
BROKERS = os.getenv("TEST_KAFKA_BROKERS")
pytestmark = pytest.mark.skipif(not DSN, reason="requires TEST_DATABASE_URL")


@asynccontextmanager
async def database():
    schema = "notifications_test_" + uuid4().hex
    async with asyncpg.create_pool(
        DSN, min_size=1, max_size=3, server_settings={"search_path": schema}
    ) as pool:
        await pool.execute(f"CREATE SCHEMA {schema}")
        try:
            async with pool.acquire() as db:
                await migrate_up(db, MIGRATIONS)
            await pool.execute("INSERT INTO users(telegram_id) VALUES(777), (888)")
            yield pool
        finally:
            await pool.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture(autouse=True)
def midday(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return datetime(2026, 12, 21, 12, tzinfo=service.APP_TIMEZONE).astimezone(
                tz
            )

    monkeypatch.setattr(service, "datetime", Clock)


def action_event(application_id):
    attempt = ClaimedAttempt(
        dispatch_id=uuid4(),
        claim_token=uuid4(),
        application=dict(
            application_id=application_id,
            user_id=1,
            source="hh",
            vacancy_id="hh:123",
            resume_id="r",
        ),
    )
    action = ApplicationAction(
        reason="employer_questions_required",
        instructions="Ответьте на вопросы",
        vacancy_url="https://hh.ru/vacancy/123",
    )
    return action_notification(attempt, action).model_dump(mode="json", by_alias=True)


def test_upgrade_preserves_partial_delivery_and_sent_event_ids():
    async def check():
        async with database() as pool:
            app_id = uuid4()
            pending = action_event(app_id)
            pending["payload"]["data"]["cover_letter"] = "a" * 4100
            sent = action_event(app_id)
            async with pool.acquire() as db:
                versions = [
                    m.version
                    for m in discover_migrations(MIGRATIONS)
                    if m.version >= "000012"
                ]
                for version in reversed(versions):
                    await migrate_down(db, MIGRATIONS, version)
                await db.execute(
                    """INSERT INTO applications
                    (application_id,user_id,source,vacancy_id,resume_id,status)
                    VALUES ($1,1,'hh','hh:123','r','awaiting_user')""",
                    app_id,
                )
                await db.execute(
                    """INSERT INTO application_notifications
                    (event_id,user_id,data,next_part,sent_at)
                    VALUES ($1,1,$2,1,NULL), ($3,1,$4,1,now())""",
                    UUID(pending["eventId"]),
                    json.dumps(pending),
                    UUID(sent["eventId"]),
                    json.dumps(sent),
                )
                assert await migrate_up(db, MIGRATIONS) == versions
            repo = NotificationsRepository(pool)
            await service.accept_message(repo, json.dumps(sent).encode())
            bot = AsyncMock()
            assert await service.deliver_once(repo, bot)
            assert not await service.deliver_once(repo, bot)
            bot.send_message.assert_awaited_once()
            assert (
                bot.send_message.await_args.kwargs["text"]
                == service.render_notification(pending)[0][1]
            )
            assert await pool.fetchval("SELECT count(sent_at) FROM notifications") == 2

    asyncio.run(check())


@pytest.mark.parametrize("stale", [False, True])
def test_delivery_after_full_page_with_identical_timestamps(stale):
    async def check():
        async with database() as pool:
            repo = NotificationsRepository(pool)
            application_id = uuid4()
            await pool.execute(
                """INSERT INTO applications
                (application_id, user_id, source, vacancy_id, resume_id, status)
                VALUES ($1,1,'hh','hh:123','r','awaiting_user')""",
                application_id,
            )
            event = action_event(application_id)
            for i in range(1, 101):
                event["eventId"] = str(UUID(int=i))
                await service.accept_message(repo, json.dumps(event).encode())
            await repo.update_settings(1, time(23), time(7))
            if stale:
                await pool.execute("UPDATE applications SET status='sent'")
            event["eventId"] = str(UUID(int=101))
            event["payload"] = dict(userId="2", kind="error_messages", text="Ошибка")
            await service.accept_message(repo, json.dumps(event).encode())
            await pool.execute(
                "UPDATE notifications SET created_at='2026-12-20 10:00+03'"
            )
            bot = AsyncMock()
            assert await service.deliver_once(repo, bot)
            bot.send_message.assert_awaited_once()
            assert bot.send_message.await_args.kwargs["chat_id"] == 888
            assert not await service.deliver_once(repo, bot)
            assert await pool.fetchval("SELECT count(sent_at) FROM notifications") == 1
            assert await pool.fetchval(
                "SELECT count(cancelled_at) FROM notifications"
            ) == (100 if stale else 0)
            if not stale:
                await repo.update_settings(1, time(9), time(19))
                assert await service.deliver_once(repo, bot)
                assert bot.send_message.await_args.kwargs["chat_id"] == 777

    asyncio.run(check())


def test_owner_archived_duplicate_and_status_recheck():
    async def check():
        async with database() as pool:
            repo = NotificationsRepository(pool)
            original, duplicate = uuid4(), uuid4()
            await pool.execute(
                """INSERT INTO applications
                (application_id,user_id,source,vacancy_id,resume_id,status) VALUES
                ($1,1,'hh','hh:123','r','sent'), ($2,1,'hh','123','r','awaiting_user')""",
                original,
                duplicate,
            )
            event = action_event(duplicate)
            event["payload"]["userId"] = "2"
            with pytest.raises(InvalidNotification):
                await service.accept_message(repo, json.dumps(event).encode())
            event["payload"]["userId"] = "1"
            await service.accept_message(repo, json.dumps(event).encode())
            await pool.execute(
                """UPDATE applications SET duplicate_of=$1,
                original_vacancy_id=vacancy_id, vacancy_id=NULL WHERE application_id=$2""",
                original,
                duplicate,
            )
            await service.accept_message(
                repo, json.dumps(action_event(duplicate)).encode()
            )
            bot = AsyncMock()
            assert not await service.deliver_once(repo, bot)
            bot.send_message.assert_not_awaited()
            assert await pool.fetchval("SELECT count(*) FROM notifications") == 1
            assert await pool.fetchval(
                "SELECT cancelled_at IS NOT NULL AND sent_at IS NULL FROM notifications"
            )

    asyncio.run(check())


def test_partial_delivery_resumes_after_retry():
    async def check():
        async with database() as pool:
            repo = NotificationsRepository(pool)
            event = action_event(uuid4())
            event["payload"] = dict(
                userId="1", kind="error_messages", text="a" * 4000 + "tail"
            )
            await service.accept_message(repo, json.dumps(event).encode())
            bot = AsyncMock()
            bot.send_message.side_effect = [
                None,
                TelegramRetryAfter(
                    method=SendMessage(chat_id=777, text="tail"),
                    message="retry",
                    retry_after=60,
                ),
                None,
            ]
            assert await service.deliver_once(repo, bot)
            assert await service.deliver_once(repo, bot)
            assert not await service.deliver_once(repo, bot)
            assert await pool.fetchval(
                "SELECT next_part=1 AND sent_at IS NULL FROM notifications"
            )
            await pool.execute("UPDATE notifications SET retry_at=now()")
            assert await service.deliver_once(NotificationsRepository(pool), bot)
            assert [
                call.kwargs["text"] for call in bot.send_message.await_args_list
            ] == ["a" * 4000, "tail", "tail"]
            assert await pool.fetchval("SELECT sent_at IS NOT NULL FROM notifications")

    asyncio.run(check())


@pytest.mark.skipif(not BROKERS, reason="requires TEST_KAFKA_BROKERS")
def test_kafka_dlq_replay_and_delivery():
    async def check():
        topic = "test.notifications." + uuid4().hex
        dlq = topic + ".invalid"
        await service.ensure_dlq_topic(BROKERS, topic)
        await service.ensure_dlq_topic(BROKERS, dlq)
        async with database() as pool:
            repo = NotificationsRepository(pool)
            application_id = uuid4()
            await pool.execute(
                """INSERT INTO applications
                (application_id,user_id,source,vacancy_id,resume_id,status)
                VALUES ($1,1,'hh','hh:123','r','awaiting_user')""",
                application_id,
            )
            payload = json.dumps(action_event(application_id)).encode()
            async with AIOKafkaProducer(
                bootstrap_servers=BROKERS, enable_idempotence=True
            ) as producer:
                for value in (b"invalid", payload, payload):
                    await producer.send_and_wait(topic, key=b"1", value=value)
                async with AIOKafkaConsumer(
                    topic,
                    bootstrap_servers=BROKERS,
                    group_id=topic,
                    enable_auto_commit=False,
                    auto_offset_reset="earliest",
                ) as consumer:
                    for _ in range(3):
                        message = await asyncio.wait_for(consumer.getone(), 15)
                        await service.process_notification_message(
                            repo, producer, consumer, message, dlq
                        )
                    assert await consumer.committed(TopicPartition(topic, 0)) == 3
            async with AIOKafkaConsumer(
                dlq,
                bootstrap_servers=BROKERS,
                auto_offset_reset="earliest",
                enable_auto_commit=False,
            ) as reader:
                invalid = await asyncio.wait_for(reader.getone(), 15)
                assert invalid.value == b"invalid"
                assert dict(invalid.headers)["original_offset"] == b"0"
            assert await pool.fetchval("SELECT count(*) FROM notifications") == 1
            bot = AsyncMock()
            assert await service.deliver_once(repo, bot)
            assert not await service.deliver_once(repo, bot)
            bot.send_message.assert_awaited_once()
            args = bot.send_message.await_args.kwargs
            assert args["chat_id"] == 777
            assert (
                args["reply_markup"].inline_keyboard[0][0].url
                == "https://hh.ru/vacancy/123"
            )

    asyncio.run(check())
