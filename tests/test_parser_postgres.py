import asyncio
import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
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


def vacancy(title="Developer"):
    from packages.vacancies import Vacancy

    return Vacancy(
        vacancyId="hh:123",
        source="hh",
        externalId="123",
        url="https://hh.ru/vacancy/123",
        title=title,
        responsibilities="Build APIs",
    )


def test_outbox_keeps_each_revision_and_fences_old_publishers():
    from services.parser.infrastructure.postgres import ParserRepository

    async def check():
        async with database() as pool:
            async with pool.acquire() as db:
                await migrate_up(db, MIGRATIONS)
            repo = ParserRepository(pool)
            assert await repo.upsert_vacancy(vacancy())
            assert not await repo.upsert_vacancy(vacancy())
            assert await repo.upsert_vacancy(vacancy("Backend"))

            async def claim():
                return await repo.claim_vacancies(batch_size=50, lease_seconds=120)

            token, rows = await claim()
            assert [(r["revision"], r["title"]) for r in rows] == [(1, "Developer")]
            assert not (await claim())[1]
            await pool.execute("UPDATE vacancy_outbox SET lease_until=now()")
            retry, again = await claim()
            assert again == rows
            assert not await repo.mark_vacancy_shipped("hh:123", 1, token)
            await repo.mark_publish_failed("hh:123", 1, retry, "offline", 60)
            assert not (await claim())[1]
            await pool.execute("UPDATE vacancy_outbox SET publish_after=now()")
            retry, again = await claim()
            assert again == rows
            assert await repo.mark_vacancy_shipped("hh:123", 1, retry)
            assert not await pool.fetchval("SELECT is_shipped FROM vacancies")
            token, rows = await claim()
            assert [(r["revision"], r["title"]) for r in rows] == [(2, "Backend")]
            assert await repo.mark_vacancy_shipped("hh:123", 2, token)
            await pool.execute(
                "UPDATE vacancies SET last_updated_at=now()-interval '2 hours'"
            )
            assert await pool.fetchval("SELECT is_shipped FROM vacancies")
            assert not (await claim())[1]

    asyncio.run(check())


def test_hh_captcha_keeps_committed_cards_and_resumes_without_duplicates():
    from aiohttp import ClientSession, web
    from aiohttp.test_utils import TestServer
    from packages.platforms import PlatformSource
    from services.parser.config import ParserConfig
    from services.parser.infrastructure.postgres import ParserRepository
    from services.parser.parsers.base import SourceAccessError
    from services.parser.pipeline import run_pipeline
    from services.parser.registry import ParserRegistry

    async def check():
        old = datetime.now(timezone.utc) - timedelta(hours=1)
        requests = []
        committed_before_captcha = []
        routes = web.RouteTableDef()

        @routes.get("/search/vacancy")
        async def hh_search(request):
            items = [
                {"vacancyId": i, "name": "Dev", "publicationTime": old.isoformat()}
                for i in (1, 2, 3)
            ]
            state = json.dumps({"vacancySearchResult": {"vacancies": items}})
            return web.Response(
                text=f'<template id="HH-Lux-InitialState">{state}</template>'
            )

        @routes.get("/vacancy/{key}")
        async def hh_detail(request):
            key = request.match_info["key"]
            requests.append(key)
            if key == "2" and requests.count("2") == 1:
                # Check visibility from another request, before the page finishes.
                committed_before_captcha.append(
                    await pool.fetchval(
                        "SELECT count(*) FROM vacancy_outbox WHERE vacancy_id='hh:1'"
                    )
                )
                raise web.HTTPFound("/account/captcha?backurl=/vacancy/2")
            return web.Response(text='<div data-qa="vacancy-description">Build</div>')

        @routes.get("/account/captcha")
        async def challenge(request):
            return web.Response(text="<html>Return to vacancy</html>")

        @routes.get("/list")
        async def habr_search(request):
            return web.json_response(
                {
                    "list": [{"id": 9, "title": "QA", "publishedAt": old.isoformat()}],
                    "meta": {"totalPages": 1},
                }
            )

        @routes.get("/vacancies/9")
        async def habr_detail(request):
            return web.Response(text='<div class="vacancy-description">Test</div>')

        app = web.Application()
        app.add_routes(routes)
        async with database() as pool, TestServer(
            app
        ) as server, ClientSession() as session:
            async with pool.acquire() as db:
                await migrate_up(db, MIGRATIONS)
            repo = ParserRepository(pool)
            await repo.save_checkpoint(PlatformSource.HH, old)
            base = str(server.make_url("/")).rstrip("/")
            config = ParserConfig(
                _env_file=".env.example",
                PARSER_HH_BASE_URL=base,
                PARSER_HH_SEARCH_URL=base + "/search/vacancy",
                PARSER_HH_REQUEST_INTERVAL_MIN_SECONDS=0.001,
                PARSER_HH_REQUEST_INTERVAL_MAX_SECONDS=0.002,
                PARSER_HABR_BASE_URL=base,
                PARSER_HABR_API_URL=base + "/list",
            )
            registry = ParserRegistry.create(session, config)
            hh, habr = await run_pipeline(repo, registry, config)
            assert isinstance(hh, SourceAccessError)
            assert requests == ["1", "2"]
            assert committed_before_captcha == [1]
            assert await repo.get_checkpoint(PlatformSource.HH) == old
            assert habr["changed"] == 1
            assert await repo.get_checkpoint(PlatformSource.HABR) > old
            assert await pool.fetchval("SELECT count(*) FROM vacancies") == 2

            hh, habr = await run_pipeline(repo, registry, config)
            assert requests == ["1", "2", "2", "3"]
            assert hh["changed"] == 2 and habr["changed"] == 0
            assert await repo.get_checkpoint(PlatformSource.HH) > old
            assert await pool.fetchval("SELECT count(*) FROM vacancies") == 4
            assert await pool.fetchval("SELECT count(*) FROM vacancy_outbox") == 4

    asyncio.run(check())


@pytest.mark.skipif(
    not os.getenv("TEST_KAFKA_BROKERS"), reason="requires TEST_KAFKA_BROKERS"
)
def test_delivery_to_kafka():
    from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
    from packages.vacancies import VacancyUpsertedEvent
    from services.parser.config import ParserConfig
    from services.parser.infrastructure.kafka import KafkaPublisher
    from services.parser.infrastructure.postgres import ParserRepository

    async def check():
        config = ParserConfig(
            _env_file=".env.example",
            KAFKA_BROKERS=os.environ["TEST_KAFKA_BROKERS"],
            KAFKA_VACANCIES_TOPIC="test.vacancies." + uuid4().hex,
        )
        async with database() as pool:
            async with pool.acquire() as db:
                await migrate_up(db, MIGRATIONS)
            repo = ParserRepository(pool)
            await repo.upsert_vacancy(vacancy())
            await repo.upsert_vacancy(vacancy("Backend"))
            await KafkaPublisher.ensure_topic(config)
            async with AIOKafkaProducer(
                bootstrap_servers=config.kafka_brokers,
                enable_idempotence=True,
                acks="all",
            ) as producer:
                publisher = KafkaPublisher(repo, producer, config)
                assert [await publisher.publish_once() for _ in range(3)] == [1, 1, 0]
            async with AIOKafkaConsumer(
                config.kafka_topic,
                bootstrap_servers=config.kafka_brokers,
                auto_offset_reset="earliest",
                enable_auto_commit=False,
            ) as consumer:
                messages = [
                    await asyncio.wait_for(consumer.getone(), 15) for _ in range(2)
                ]
            events = [
                VacancyUpsertedEvent.model_validate_json(m.value) for m in messages
            ]
            assert [m.key for m in messages] == [b"hh:123"] * 2
            assert [(e.payload.revision, e.payload.title) for e in events] == [
                (1, "Developer"),
                (2, "Backend"),
            ]
            assert events[0].event_id != events[1].event_id

    asyncio.run(check())


@pytest.mark.parametrize("tracked", [True, False])
def test_old_parser_version_keeps_pending_event_and_resumes(tmp_path, tracked):
    from shutil import copyfile
    from services.migrations.runner import migrate_down

    async def check():
        async with database() as pool:
            async with pool.acquire() as db:
                for path in MIGRATIONS.glob("*.sql"):
                    if int(path.name[:6]) <= 6 or path.name.startswith("000010"):
                        copyfile(path, tmp_path / path.name.replace("000010", "000007"))
                await migrate_up(db, tmp_path)
                if not tracked:
                    await db.execute("DROP TABLE schema_migrations")
                event_id = uuid4()
                await db.execute(
                    """INSERT INTO vacancies
                    (vacancy_id,source,external_id,url,title,responsibilities,pending_event_id)
                    VALUES ('hh:1','hh','1','https://hh.ru/vacancy/1','Go','Build',$1)""",
                    event_id,
                )
                applied = await migrate_up(db, MIGRATIONS)
                assert (
                    await db.fetchval("SELECT event_id FROM vacancy_outbox") == event_id
                )
                assert await db.fetchval(
                    "SELECT to_regclass('resume_to_user') IS NOT NULL"
                )
                assert not await migrate_up(db, MIGRATIONS)
                for version in reversed(applied):
                    if version < "000011":
                        break
                    await migrate_down(db, MIGRATIONS, version)
                assert (
                    await db.fetchval("SELECT pending_event_id FROM vacancies")
                    == event_id
                )

    asyncio.run(check())


def test_database_constraints_on_real_domain_tables():
    from services.parser.infrastructure.postgres import ParserRepository

    async def check():
        async with database() as pool:
            async with pool.acquire() as db:
                await migrate_up(db, MIGRATIONS)
            await ParserRepository(pool).upsert_vacancy(vacancy())
            with pytest.raises(asyncpg.UniqueViolationError):
                await pool.execute(
                    """INSERT INTO vacancies (vacancy_id,source,external_id,url,title,responsibilities)
                        SELECT 'hh:other',source,external_id,url,title,responsibilities FROM vacancies"""
                )
            repo = ApplicationsRepository(pool)
            result = await repo.create_from_match(
                CreateApplicationRequest(
                    telegram_id=45,
                    candidate={"source": "hh", "vacancy_id": "1", "resume_id": "r"},
                )
            )
            with pytest.raises(asyncpg.UniqueViolationError):
                await pool.execute(
                    """INSERT INTO applications(application_id,user_id,source,vacancy_id,resume_id)
                    SELECT $1,user_id,source,vacancy_id,resume_id FROM applications""",
                    uuid4(),
                )
            dispatch = await repo.enqueue(result.application_id, telegram_id=45)
            with pytest.raises(asyncpg.UniqueViolationError):
                await pool.execute(
                    """INSERT INTO application_attempts(dispatch_id,application_id)
                    VALUES ($1,$2)""",
                    dispatch,
                    result.application_id,
                )

    asyncio.run(check())
