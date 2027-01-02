import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from packages.applications.letters import CoverLetterResponse
from packages.applications.models import ApplicationAction, PlatformResult
from packages.applications.repository import ApplicationsRepository, DispatchNotAllowed
from packages.runtime import kafka
from packages.runtime.timezone import APP_TIMEZONE, in_working_hours
from services.bot.backend.applications.dispatch import ApplicationDispatchService, STALE
from services.bot.backend.applications.queue import DispatchRepository
from services.bot.features.applications.client import ApplicationsClient
from services.bot.features.notifications.repository import NotificationsRepository
from services.bot.features.notifications.service import (
    accept_message,
    render_notification,
)
from services.integration.applications import broker
from services.integration.applications.config import DispatchConfig
from services.integration.applications.api import ApplicationsApi
from services.integration.applications.hh import HHPlatform
from services.integration.applications.preparation import ApplicationPreparation
from services.integration.applications.worker import execute_attempt
from services.migrations.runner import migrate_up, migrate_down

NOW = datetime(2027, 1, 2, 9, tzinfo=APP_TIMEZONE)


def test_hour_boundaries():
    assert not in_working_hours(NOW - timedelta(seconds=1))
    assert in_working_hours(NOW)
    assert in_working_hours(NOW + timedelta(hours=10, seconds=-1))
    assert not in_working_hours(NOW + timedelta(hours=10))


@asynccontextmanager
async def database(auto=True):
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires TEST_DATABASE_URL")
    schema = "dispatch_" + uuid4().hex
    migrations = Path(__file__).resolve().parents[1] / "infra/postgres/migrations"
    async with asyncpg.create_pool(
        dsn, min_size=1, max_size=4, server_settings={"search_path": schema}
    ) as pool:
        await pool.execute(f"CREATE SCHEMA {schema}")
        try:
            async with pool.acquire() as db:
                await migrate_up(db, migrations)
            await pool.execute("""
                INSERT INTO users (telegram_id) VALUES (777);
                INSERT INTO user_settings(user_id,specializations,city) VALUES(1,'{go}','Moscow');
                INSERT INTO resume(resume_id,title,text) VALUES ('cv','Go','Go backend');
                INSERT INTO resume_to_user(resume_id,user_id,source) VALUES ('cv',1,'hh');
                INSERT INTO matching_results VALUES('job',gen_random_uuid(),1,1,1,'[]');
                INSERT INTO matching_state(user_id,settings_revision,resume_ids_by_source)
                    VALUES(1,1,'{"hh":"cv","habr":null}');
            """)
            await pool.execute("UPDATE user_settings SET auto_apply_enabled=$1", auto)
            yield pool
            async with pool.acquire() as db:
                await migrate_down(db, migrations, "000016")
        finally:
            await pool.execute(f"DROP SCHEMA {schema} CASCADE")


async def suggestion(pool, number=1, score=0.8):
    await pool.execute(
        """
        INSERT INTO vacancies(vacancy_id,source,external_id,url,title,responsibilities,published_at)
        VALUES ('hh:'||$1,'hh',$1,'https://hh.ru/vacancy/'||$1,'Go '||$1,'APIs',$2)
    """,
        str(number),
        NOW + timedelta(minutes=number),
    )
    return await pool.fetchval(
        """
        INSERT INTO applications(application_id,user_id,source,vacancy_id,vacancy_revision,resume_id,score,matching_job_id)
        VALUES(gen_random_uuid(),1,'hh',$1,1,'cv',$2,'job') RETURNING application_id
    """,
        f"hh:{number}",
        score,
    )


def test_manual_offers_and_revalidation():
    async def check():
        async with database(False) as pool:
            ids = [
                await suggestion(pool, i, score)
                for i, score in enumerate([0.9, 0.8, 0.9])
            ]
            queue = DispatchRepository(pool)
            offers = AsyncMock()
            client = AsyncMock()
            service = ApplicationDispatchService(queue, client, offers)
            await asyncio.gather(queue.schedule(NOW), queue.schedule(NOW))
            for _ in ids:
                assert await service.process_one(NOW)
            await queue.schedule(NOW + timedelta(hours=1))
            assert not await service.process_one(NOW)
            tasks = [call.args[0] for call in offers.await_args_list]
            assert [t.application_id for t in tasks] == [ids[2], ids[0], ids[1]]
            client.dispatch.assert_not_awaited()
            key = tasks[0].dispatch_id
            assert await service.decide(888, key, True) == STALE
            assert await service.decide(777, key, True) != STALE
            assert await service.decide(777, key, True) == STALE
            assert await service.process_one(NOW)
            assert client.dispatch.await_args.args[1].mode == "manual"
            await pool.execute("UPDATE vacancies SET revision=2")
            assert await service.decide(777, tasks[1].dispatch_id, True) == STALE

    asyncio.run(check())


def test_retry_id_and_stale_settings():
    async def check():
        async with database() as pool:
            app_id = await suggestion(pool)
            queue = DispatchRepository(pool)
            await queue.schedule(NOW)
            client = AsyncMock()
            client.dispatch.side_effect = [TimeoutError(), None]
            service = ApplicationDispatchService(queue, client, AsyncMock())
            assert await service.process_one(NOW)
            await pool.execute("UPDATE bot_application_dispatches SET retry_at=now()")
            assert await service.process_one(NOW)
            first, second = client.dispatch.await_args_list
            assert first == second
            await pool.execute(
                "UPDATE user_settings SET auto_apply_enabled=false,settings_revision=2"
            )
            with pytest.raises(DispatchNotAllowed):
                await ApplicationsRepository(pool).enqueue(
                    app_id, **first.args[1].model_dump()
                )
            await pool.execute(
                "UPDATE user_settings SET auto_apply_enabled=true,settings_revision=1; UPDATE resume_to_user SET is_active=false"
            )
            assert not await pool.fetchval("SELECT 1 FROM dispatch_candidates")

    asyncio.run(check())


async def claim(repo):
    [command] = await repo.pending_outbox()
    brokers = os.getenv("TEST_KAFKA_BROKERS")
    if brokers:
        topic = "test.dispatch." + uuid4().hex
        config = DispatchConfig(brokers=brokers, applications_topic=topic)
        await kafka.ensure_topics(brokers, [topic])
        async with AIOKafkaProducer(
            bootstrap_servers=brokers
        ) as producer, AIOKafkaConsumer(
            topic, bootstrap_servers=brokers, auto_offset_reset="earliest"
        ) as consumer:
            assert await broker.publish_outbox_once(repo, producer, config) == 1
            message = await asyncio.wait_for(consumer.getone(), 10)
            assert message.key == str(command.application_id).encode()
            assert message.value == command.model_dump_json().encode()
            await broker.accept_message(repo, producer, config, message)
    else:
        await repo.mark_published(command.dispatch_id)
        assert await repo.accept(command)
    return await repo.claim_next()


def test_questions_to_sent():
    async def check():
        async with database() as pool:
            app_id = await suggestion(pool)
            repo = ApplicationsRepository(pool)
            api = ApplicationsApi(repo, lambda _: None, dispatch_enabled=True)
            app = web.Application()
            app.router.add_post("/applications/{application_id}/dispatch", api.dispatch)
            async with TestClient(TestServer(app)) as http:
                client = ApplicationsClient(
                    http.session, str(http.make_url("/")), "test"
                )
                queue = DispatchRepository(pool)
                service = ApplicationDispatchService(queue, client, AsyncMock())
                await queue.schedule(NOW)
                assert await service.process_one(NOW)
                attempt = await claim(repo)
                letters = AsyncMock()
                letters.generate.side_effect = [
                    CoverLetterResponse(
                        coverLetter=None,
                        questionsForUser=[
                            {"questionId": "start", "text": "Когда?"},
                            {"questionId": "hours", "text": "Сколько часов?"},
                        ],
                    ),
                    CoverLetterResponse(
                        coverLetter="Готов работать 30 часов.", questionsForUser=[]
                    ),
                ]
                gateway = AsyncMock()
                gateway.prepare.return_value.send.return_value = PlatformResult(
                    status="sent", sent_at=NOW, submitted_by_worker=True
                )
                platform = HHPlatform(
                    ApplicationPreparation(letters), gateway, auto_apply_enabled=True
                )
                await execute_attempt(repo, platform, attempt)
                gateway.prepare.assert_not_awaited()
                [event] = await repo.pending_notifications()
                await accept_message(
                    NotificationsRepository(pool), event.model_dump_json(by_alias=True)
                )
                _, keyboard = render_notification(
                    event.model_dump(mode="json", by_alias=True), interactive=True
                )
                assert (
                    keyboard.inline_keyboard[-1][0].callback_data
                    == f"app:act:{event.event_id}"
                )
                assert await service.act(888, event_id=event.event_id) == STALE
                prompt = await service.act(777, event_id=event.event_id)
                assert prompt.question.question_id == "start"
                await queue.remember_prompt(777, 101, prompt)
                service = ApplicationDispatchService(
                    DispatchRepository(pool), client, AsyncMock()
                )
                prompt = await service.act(777, message_id=101, answer="Завтра")
                assert prompt.question.question_id == "hours"
                assert await service.act(777, message_id=101, answer="Ошибка") == STALE
                await queue.remember_prompt(777, 102, prompt)
                await service.act(777, message_id=102, answer="30")
                assert await service.act(777, event_id=event.event_id) == STALE
                assert await service.process_one(NOW)
                second = await claim(repo)
                assert second.dispatch_id != attempt.dispatch_id
                assert second.application.answers == {"start": "Завтра", "hours": "30"}
                await execute_attempt(repo, platform, second)
                assert (
                    letters.generate.await_args.args[0].answers
                    == second.application.answers
                )
                assert (await repo.get_owned(app_id, 777)).status == "sent"
                assert await pool.fetchval("SELECT mode FROM applications") == "auto"
                gateway.prepare.return_value.send.assert_awaited_once()

    asyncio.run(check())


@pytest.mark.parametrize("started", [False, True])
def test_auth_retry_or_confirmation_only(started):
    async def check():
        async with database(False) as pool:
            app_id = await suggestion(pool)
            await pool.execute("UPDATE applications SET matching_job_id=NULL")
            repo = ApplicationsRepository(pool)
            await repo.enqueue(app_id, mode="manual")
            attempt = await claim(repo)
            if started:
                assert await repo.mark_call_started(attempt)
            action = ApplicationAction(
                reason="refresh_auth",
                instructions="Войдите на площадку.",
                vacancy_url="https://hh.ru/vacancy/1",
            )
            assert await repo.finish(
                attempt,
                PlatformResult(
                    status="awaiting_user",
                    action=action,
                    reason=action.reason,
                ),
            )
            [event] = await repo.pending_notifications()
            await accept_message(
                NotificationsRepository(pool), event.model_dump_json(by_alias=True)
            )
            queue = DispatchRepository(pool)
            client = AsyncMock()
            client.check.return_value.status = "awaiting_user"
            service = ApplicationDispatchService(queue, client, AsyncMock())
            await service.act(777, event_id=event.event_id)
            if started:
                client.check.assert_awaited_once_with(app_id, 777)
                assert not await service.process_one(NOW)
            else:
                client.check.assert_not_awaited()
                assert await service.process_one(NOW)
                request = client.dispatch.await_args.args[1]
                assert request.previous_dispatch_id == attempt.dispatch_id
                assert request.mode == "manual"
                assert (
                    await repo.enqueue(app_id, **request.model_dump())
                    == request.dispatch_id
                )

    asyncio.run(check())


def test_notification_window_and_recovery_after_committed_dispatch():
    async def check():
        async with database(False) as pool:
            await suggestion(pool)
            queue = DispatchRepository(pool)
            await pool.execute(
                "INSERT INTO notification_settings(user_id,window_start,window_end) VALUES(1,'23:00','07:00')"
            )
            await queue.schedule(NOW)
            assert not await queue.claim(NOW)
            offer = await queue.claim(NOW.replace(hour=23))
            assert await queue.decide(777, offer.dispatch_id, True)
            task = await queue.claim(NOW.replace(hour=23))
            await ApplicationsRepository(pool).enqueue(
                task.application_id,
                telegram_id=777,
                dispatch_id=task.dispatch_id,
                mode=task.mode,
                expected_matching_job_id="job",
            )
            assert not await queue.claim(NOW)
            assert (
                await pool.fetchval("SELECT state FROM bot_application_dispatches")
                == "accepted"
            )
            assert await pool.fetchval("SELECT count(*) FROM application_attempts") == 1

    asyncio.run(check())


def test_junior_dev_qa_only_and_browser_availability():
    async def check():
        async with database() as pool:
            await pool.execute(
                "UPDATE user_settings SET specializations='{development,testing}'"
            )
            for number, title in enumerate(
                [
                    "Младший тестировщик ПО",
                    "Стажёр Java-разработчик",
                    "Junior Developer",
                    "Team Lead Junior Developer",
                    "Junior/Middle QA",
                    "Junior Project Manager",
                    "Инженер технической поддержки",
                    "Java Developer",
                    "Разработчик курса для junior",
                ]
            ):
                await suggestion(pool, number)
                await pool.execute(
                    "UPDATE vacancies SET title=$1 WHERE external_id=$2",
                    title,
                    str(number),
                )
            queue = DispatchRepository(pool, junior_dev_qa_only=True)
            await queue.schedule(NOW)
            assert (
                await pool.fetchval("SELECT count(*) FROM bot_application_dispatches")
                == 3
            )
            await pool.execute(
                "INSERT INTO browser_jobs(id,user_id,source,kind,status,message_id) VALUES(gen_random_uuid(),1,'hh','login','ready',1)"
            )
            assert not await queue.claim(NOW)
            await pool.execute("UPDATE browser_jobs SET status='cancelled'")
            assert (await queue.claim(NOW)).title == "Junior Developer"

    asyncio.run(check())


def test_auto_limit_is_shared_and_idempotent():
    async def check():
        async with database() as pool:
            ids = [await suggestion(pool, n) for n in range(22)]
            repo = ApplicationsRepository(pool)
            await pool.execute(
                "UPDATE applications SET source='habr' WHERE application_id=$1", ids[0]
            )
            first = await repo.enqueue(ids[0], mode="auto")
            for app in ids[1:19]:
                await repo.enqueue(app, mode="auto")
            last = await asyncio.gather(
                *(repo.enqueue(app, mode="auto") for app in ids[19:21]),
                return_exceptions=True,
            )
            assert sum(isinstance(x, DispatchNotAllowed) for x in last) == 1
            assert await repo.enqueue(ids[0], mode="auto", dispatch_id=first) == first
            assert await pool.fetchval("SELECT count(*) FROM application_outbox") == 20
            await repo.enqueue(ids[21], mode="manual")
            remaining = ids[19] if isinstance(last[0], DispatchNotAllowed) else ids[20]
            await pool.execute(
                "UPDATE application_attempts SET created_at=now()-interval '2 hours' WHERE dispatch_id=$1",
                first,
            )
            with pytest.raises(DispatchNotAllowed):
                await repo.enqueue(remaining, mode="auto")
            await pool.execute(
                "UPDATE application_attempts SET status='sent',platform_call_started_at=now() WHERE dispatch_id=$1",
                first,
            )
            with pytest.raises(DispatchNotAllowed):
                await repo.enqueue(remaining, mode="auto")
            await pool.execute(
                "UPDATE application_attempts SET platform_call_started_at=created_at WHERE dispatch_id=$1",
                first,
            )
            await repo.enqueue(remaining, mode="auto")

    asyncio.run(check())


def test_disabled_letters_skip_generation_and_existing_drafts():
    async def check():
        async with database() as pool:
            app_id = await suggestion(pool)
            repo = ApplicationsRepository(pool)
            await repo.enqueue(app_id, mode="auto")
            attempt = await claim(repo)
            letters = AsyncMock()
            gateway = AsyncMock()
            gateway.prepare.return_value.send.return_value = PlatformResult(
                status="sent", sent_at=NOW, submitted_by_worker=True
            )
            preparation = ApplicationPreparation(letters, enabled=False)
            assert (
                await preparation.cover_letter(
                    attempt.application.model_copy(update={"cover_letter": "draft"})
                )
                is None
            )
            await execute_attempt(
                repo, HHPlatform(preparation, gateway, auto_apply_enabled=True), attempt
            )
            letters.generate.assert_not_awaited()
            gateway.prepare.assert_awaited_once_with(attempt.application, None)
            assert await pool.fetchval(
                "SELECT status='sent' AND cover_letter IS NULL FROM applications"
            )

    asyncio.run(check())


def test_habr_grade_and_hourly_queue_rollover():
    async def check():
        async with database() as pool:
            await pool.execute("""
                UPDATE user_settings SET specializations='{development,testing}';
                INSERT INTO resume(resume_id,title,text) VALUES ('second','Java','Java backend');
                INSERT INTO resume_to_user(resume_id,user_id,source) VALUES ('second',1,'habr');
                UPDATE matching_state SET resume_ids_by_source='{"hh":"cv","habr":"second"}';
                INSERT INTO vacancies(vacancy_id,source,external_id,url,title,responsibilities)
                VALUES ('habr:1','habr','1','https://career.habr.com/vacancies/1','Automation QA','Навыки: Java. Квалификация: Junior.'),
                       ('habr:2','habr','2','https://career.habr.com/vacancies/2','Junior Developer','Навыки: Java. Квалификация: Middle.');
                INSERT INTO applications(application_id,user_id,source,vacancy_id,vacancy_revision,resume_id,score,matching_job_id)
                SELECT gen_random_uuid(),1,'habr',vacancy_id,1,'second',0.9,'job' FROM vacancies;
            """)
            queue = DispatchRepository(pool, junior_dev_qa_only=True)
            await queue.schedule(NOW)
            assert (
                await pool.fetchval("SELECT count(*) FROM bot_application_dispatches")
                == 1
            )
            previous = await suggestion(pool, 99)
            await pool.execute(
                """
                INSERT INTO application_attempts(dispatch_id,application_id,requested_mode,status,created_at)
                SELECT gen_random_uuid(),$1,'auto','failed',$2 FROM generate_series(1,20)
            """,
                previous,
                NOW,
            )
            assert await queue.claim(NOW) is None
            task = await queue.claim(NOW + timedelta(hours=1))
            assert task.title == "Automation QA"

    asyncio.run(check())


@pytest.mark.parametrize("limit", [0, 1])
def test_configured_hourly_limit_blocks_bot_and_integration(monkeypatch, limit):
    monkeypatch.setenv("AUTO_APPLY_HOURLY_LIMIT", str(limit))

    async def check():
        async with database() as pool:
            app_id = await suggestion(pool)
            queue = DispatchRepository(pool)
            repo = ApplicationsRepository(pool)
            await queue.schedule(NOW)
            if limit:
                other = await suggestion(pool, 2)
                await pool.execute(
                    """
                    INSERT INTO application_attempts(dispatch_id,application_id,requested_mode,status,created_at)
                    VALUES(gen_random_uuid(),$1,'auto','failed',$2)
                    """,
                    other,
                    NOW,
                )
            assert await queue.claim(NOW) is None
            await pool.execute(
                "UPDATE application_attempts SET created_at=clock_timestamp()"
            )
            with pytest.raises(DispatchNotAllowed, match="Hourly"):
                await repo.enqueue(app_id, mode="auto")
            await repo.enqueue(app_id, mode="manual")

    asyncio.run(check())
