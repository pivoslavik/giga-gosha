import asyncio
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import pytest

from packages.applications.letters import CoverLetterRequest
from packages.matching import Completed, Incremental, Initial
from packages.runtime import kafka
from packages.vacancies import Vacancy
from services.bot.backend.matching.repository import MatchingRepository as BotRepository
from services.bot.backend.matching.service import MatchingService as BotService
from services.migrations.runner import discover_migrations, migrate_up, migrate_down
from services.ml.config import BrokerConfig
from services.ml.embeddings import Embeddings
from services.ml.cover_letter.repository import LetterRepository
from services.ml.indexing.repository import IndexRepository
from services.ml.indexing.service import IndexService, Upserted
from services.ml.matching.publisher import publish_once
from services.ml.matching.repository import MatchingRepository
from services.ml.matching.service import MatchingService
from services.ml.runtime import workers
from services.parser.infrastructure.postgres import ParserRepository

DSN = os.getenv("TEST_DATABASE_URL")
BROKERS = os.getenv("TEST_KAFKA_BROKERS")
pytestmark = pytest.mark.skipif(not DSN, reason="requires TEST_DATABASE_URL")
MIGRATIONS = Path(__file__).resolve().parents[1] / "infra/postgres/migrations"
NOW = datetime(2026, 12, 10, 6, tzinfo=timezone.utc)


@asynccontextmanager
async def database():
    schema = "matching_" + uuid4().hex
    async with asyncpg.create_pool(
        DSN, min_size=1, max_size=5, server_settings={"search_path": schema}
    ) as pool:
        await pool.execute(f"CREATE SCHEMA {schema}")
        try:
            async with pool.acquire() as db:
                await migrate_up(db, MIGRATIONS)
            await pool.execute("""
                INSERT INTO users (telegram_id) VALUES (10),(20);
                INSERT INTO user_settings(user_id,specializations,city,preferred_schedules)
                VALUES (1,'{development}','Москва','{flexible}');
                INSERT INTO resume(resume_id,title,text) VALUES ('r','Go','Go backend'),('other','Java','Java');
                INSERT INTO resume_to_user(resume_id,user_id,source) VALUES ('r',1,'hh'),('other',2,'hh');
            """)
            yield pool
        finally:
            await pool.execute(f"DROP SCHEMA {schema} CASCADE")


def vacancy(number=1, **changes):
    values = dict(
        source="hh",
        title="Go backend",
        responsibilities="Go API",
        publishedAt=NOW,
        workFormat="remote",
        city="Казань",
    )
    values.update(changes)
    return Vacancy(
        vacancyId=f"{values['source']}:{number}",
        externalId=str(number),
        url=f"https://hh.ru/vacancy/{number}",
        **values,
    )


class Encoder:
    name = "test"

    def __init__(self):
        self.calls = []

    async def encode(self, text, *, resume=False):
        self.calls.append((text, resume))
        return [1.0, 0.0] if "Go" in text else [0.0, 1.0]


def test_index_cursor_snapshot_delivery_and_resume_ownership():
    async def check():
        async with database() as pool:
            encoder = Encoder()
            index = IndexService(IndexRepository(pool), encoder)
            bot = BotService(BotRepository(pool))
            repository = MatchingRepository(pool)
            matching = MatchingService(repository, encoder)
            assert not await bot.prepare(1, NOW - timedelta(seconds=1))
            assert not await bot.prepare(1, NOW + timedelta(hours=10))
            await ParserRepository(pool).upsert_vacancy(vacancy())
            await index.index(vacancy())
            await index.index(vacancy())
            await asyncio.gather(
                index.index(vacancy(revision=2)), index.index(vacancy(revision=2))
            )
            await index.index(vacancy(revision=1))
            assert len(encoder.calls) == 1
            assert await pool.fetchval("SELECT cursor FROM index_counter") == 2
            await index.index(vacancy(revision=3, responsibilities="Go and PostgreSQL"))
            assert len(encoder.calls) == 2
            await index.index(vacancy(2, workFormat="hybrid"))
            await index.index(vacancy(3, source="habr"))
            await index.index(vacancy(4, schedule="shift"))
            await index.index(vacancy(5, workFormat=None, responsibilities="Java"))
            await index.index(vacancy(6, workFormat="office", city=None))
            await index.index(vacancy(7, publishedAt=NOW - timedelta(days=8)))
            await index.index(vacancy(8, title="QA", responsibilities="Тестирование"))
            await index.index(
                vacancy(9, workFormat="office", city="москва", schedule="flexible")
            )

            job = await bot.prepare(1, NOW)
            assert isinstance(job.payload.search, Initial)
            assert job == await bot.prepare(1, NOW)
            await bot.repository.mark_published(job.payload.job_id)
            assert await bot.prepare(1, NOW + timedelta(minutes=20)) is None
            await matching.handle(job)
            await matching.handle(job)
            assert await pool.fetchval("SELECT count(*) FROM matching_results") == 1
            sender = AsyncMock()
            sender.send_and_wait.side_effect = TimeoutError
            with pytest.raises(TimeoutError):
                await publish_once(repository, sender, "results")
            failed = sender.send_and_wait.await_args
            sender.send_and_wait.side_effect = None
            await publish_once(repository, sender, "results")
            assert sender.send_and_wait.await_args == failed
            assert await repository.pending() == []
            event = Completed.model_validate_json(failed.kwargs["value"])
            assert [v.vacancy_id for v in event.payload.items] == [
                "hh:1",
                "hh:6",
                "hh:9",
                "hh:5",
            ]
            assert event.payload.index_cursor == 11
            await bot.handle(event)
            await bot.handle(event)
            assert await pool.fetchval("SELECT count(*) FROM applications") == 4
            assert await pool.fetchval("SELECT index_cursor FROM matching_state") == 11
            assert await bot.prepare(1, NOW + timedelta(minutes=9)) is None

            application = await pool.fetchval(
                "SELECT application_id FROM applications WHERE vacancy_id='hh:1'"
            )
            letters = LetterRepository(pool)
            request = CoverLetterRequest(
                applicationId=application,
                userId="1",
                vacancyId="hh:1",
                vacancyRevision=3,
                resumeId="r",
                employerQuestions=[],
                answers={},
            )
            assert not await letters.context(request)
            await pool.execute("UPDATE vacancies SET revision=3")
            assert (await letters.context(request))["resume"] == "Go backend"
            for change in (
                {"user_id": "2"},
                {"vacancy_revision": 2},
                {"resume_id": "other"},
            ):
                assert not await letters.context(request.model_copy(update=change))

            second = await bot.prepare(1, NOW + timedelta(minutes=10))
            assert isinstance(second.payload.search, Incremental)
            await matching.handle(second)
            (empty,) = await repository.pending()
            assert empty.payload.items == []
            await bot.handle(empty)
            await repository.mark_published(empty.payload.job_id)
            assert (
                await pool.fetchval("SELECT pending_job_id FROM matching_state") is None
            )
            await index.index(vacancy(10, publishedAt=NOW - timedelta(days=9)))
            await matching.handle(await bot.prepare(1, NOW + timedelta(minutes=20)))
            (late,) = await repository.pending()
            assert [v.vacancy_id for v in late.payload.items] == ["hh:10"]
            assert encoder.calls.count(("Go backend", True)) == 1
            await pool.execute("UPDATE user_settings SET settings_revision=2")
            await bot.handle(late)
            assert await pool.fetchval("SELECT index_cursor FROM matching_state") == 11
            new = await bot.prepare(1, NOW + timedelta(minutes=21))
            assert isinstance(new.payload.search, Initial)
            await pool.execute(
                "UPDATE resume_to_user SET is_active=false WHERE user_id=1"
            )
            await matching.handle(new)
            for result in await repository.pending():
                await bot.handle(result)
            assert await pool.fetchval("SELECT index_cursor FROM matching_state") == 11
            assert await pool.fetchval("SELECT count(*) FROM applications") == 4
            async with pool.acquire() as db:
                versions = [
                    m.version
                    for m in discover_migrations(MIGRATIONS)
                    if m.version >= "000014"
                ]
                for version in reversed(versions):
                    await migrate_down(db, MIGRATIONS, version)
                assert await migrate_up(db, MIGRATIONS) == versions

    asyncio.run(check())


def test_new_resume_updates_only_untouched_suggestions():
    async def check():
        async with database() as pool:
            bot = BotService(BotRepository(pool))
            encoder = Encoder()
            index = IndexService(IndexRepository(pool), encoder)
            repository = MatchingRepository(pool)
            matching = MatchingService(repository, encoder)
            for i in (1, 2, 3):
                await index.index(vacancy(i))
            await matching.handle(await bot.prepare(1, NOW))
            (result,) = await repository.pending()
            await bot.handle(result)
            await repository.mark_published(result.payload.job_id)
            await pool.execute("""
                UPDATE applications SET status='sent' WHERE vacancy_id='hh:2';
                INSERT INTO application_attempts(dispatch_id,application_id,status)
                    SELECT gen_random_uuid(), application_id, 'failed' FROM applications WHERE vacancy_id='hh:3';
                UPDATE resume_to_user SET is_active=false WHERE user_id=1;
                INSERT INTO resume(resume_id,title,text) VALUES ('new','Java','Java backend');
                INSERT INTO resume_to_user(resume_id,user_id,source) VALUES ('new',1,'hh');
            """)
            changed = await bot.prepare(1, NOW + timedelta(seconds=30))
            assert isinstance(changed.payload.search, Initial)
            await matching.handle(changed)
            (new,) = await repository.pending()
            await bot.handle(new)
            await bot.handle(result)
            rows = await pool.fetch(
                "SELECT resume_id,status FROM applications ORDER BY vacancy_id"
            )
            assert [tuple(row) for row in rows] == [
                ("new", "ready"),
                ("r", "sent"),
                ("r", "ready"),
            ]

    asyncio.run(check())


@pytest.mark.skipif(not BROKERS, reason="requires TEST_KAFKA_BROKERS")
def test_matching_kafka_round_trip(monkeypatch):
    async def check():
        encoder = Encoder()
        if os.getenv("TEST_ML_EMBEDDINGS") == "1":
            encoder = Embeddings.load(
                os.environ["ML_EMBEDDING_MODEL"], os.environ["ML_EMBEDDING_REVISION"]
            )
        prefix = "test." + uuid4().hex
        for name, value in {
            "KAFKA_BROKERS": BROKERS,
            "KAFKA_MATCHING_TOPIC": prefix + ".jobs",
            "KAFKA_MATCHING_RESULTS_TOPIC": prefix + ".results",
            "KAFKA_VACANCIES_TOPIC": prefix + ".vacancies",
            "KAFKA_VACANCIES_GROUP": prefix + ".index",
            "KAFKA_MATCHING_JOBS_GROUP": prefix + ".ml",
            "KAFKA_MATCHING_RESULTS_GROUP": prefix + ".bot",
            "KAFKA_MATCHING_DLQ_TOPIC": prefix + ".dlq",
            "KAFKA_VACANCIES_DLQ_TOPIC": prefix + ".bad",
            "KAFKA_VACANCIES_PARTITIONS": "1",
            "KAFKA_VACANCIES_REPLICATION_FACTOR": "1",
            "KAFKA_MATCHING_PARTITIONS": "1",
            "KAFKA_MATCHING_REPLICATION_FACTOR": "1",
        }.items():
            monkeypatch.setenv(name, value)
        config = BrokerConfig()
        async with database() as pool, kafka.publishing(BROKERS) as sender:
            await config.ensure_topics()
            await kafka.ensure_topics(BROKERS, [config.vacancies_topic])
            bot = BotService(BotRepository(pool))
            event = Upserted(
                eventId=uuid4(),
                type="vacancy.upserted",
                version=1,
                occurredAt=NOW,
                payload=vacancy(),
            )
            await kafka.publish(sender, config.vacancies_topic, event, "hh:1")
            async with asyncio.timeout(45), asyncio.TaskGroup() as group:
                ml = group.create_task(workers(pool, config, encoder))
                result_consumer = group.create_task(
                    kafka.consume(
                        kafka.consumer(
                            BROKERS,
                            config.matching_results_topic,
                            config.matching_results_group,
                        ),
                        sender,
                        config.matching_dlq_topic,
                        Completed,
                        lambda e: e.payload.user_id,
                        bot.handle,
                    )
                )
                while not await pool.fetchval("SELECT cursor FROM index_counter"):
                    await asyncio.sleep(0.2)
                job = await bot.prepare(1, NOW)
                await kafka.publish(sender, config.matching_topic, job, "1")
                await bot.repository.mark_published(job.payload.job_id)
                while not await pool.fetchval(
                    "SELECT index_cursor FROM matching_state"
                ):
                    await asyncio.sleep(0.2)
                assert (
                    await pool.fetchval(
                        "SELECT vacancy_id FROM applications WHERE status='ready'"
                    )
                    == "hh:1"
                )
                ml.cancel()
                result_consumer.cancel()

    asyncio.run(check())
