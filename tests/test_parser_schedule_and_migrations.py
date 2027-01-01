import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from services.parser import scheduler
from datetime import datetime, timedelta, timezone
from pathlib import Path

from services.migrations.runner import discover_migrations
from services.parser.config import ParserConfig
from services.parser.registry import ParserRegistry
from services.parser.pipeline import run_platform_pass
from packages.vacancies import Vacancy
from packages.platforms import PlatformSource

ROOT = Path(__file__).resolve().parents[1]


def make_config():
    return ParserConfig(
        _env_file=None,
        health_port=8080,
        interval_seconds=600,
        initial_lookback_days=7,
        request_timeout_seconds=30,
        max_pages=50,
        page_size=100,
        max_concurrent_requests=5,
        http_user_agent="GigaGoshaTests/1.0 (educational project)",
        hh_base_url="https://hh.ru",
        hh_search_url="https://hh.ru/search/vacancy",
        hh_professional_role_ids=[156, 160],
        habr_api_url="https://career.habr.com/api/frontend/vacancies",
        habr_base_url="https://career.habr.com",
        event_type="vacancy.upserted",
        kafka_brokers="localhost:9092",
        kafka_topic="vacancies.upserted.v1",
        kafka_partitions=1,
        kafka_replication_factor=1,
        publish_idle_seconds=5,
        publish_batch_size=50,
        detail_refresh_seconds=3600,
        publish_error_retry_seconds=60,
        publish_lease_seconds=120,
    )


def test_parser_waits_only_for_remaining_interval(monkeypatch):
    loop = Mock()
    loop.time.side_effect = [0, 40, 600, 1300]
    pauses = []

    async def sleep(delay):
        pauses.append(delay)
        if len(pauses) == 2:
            raise asyncio.CancelledError

    clock = Mock(
        get_running_loop=lambda: loop,
        sleep=sleep,
        CancelledError=asyncio.CancelledError,
    )
    pipeline = AsyncMock()
    monkeypatch.setattr(scheduler, "asyncio", clock)
    monkeypatch.setattr(scheduler, "run_pipeline", pipeline)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            scheduler.scheduler_loop(
                None, None, ParserConfig(_env_file=ROOT / ".env.example")
            )
        )
    assert pipeline.await_count == 2
    assert pauses == [560, 0]


def test_parser_registry_shares_one_configured_concurrency_limit():
    registry = ParserRegistry.create(session=object(), config=make_config())

    assert len(registry) == 2
    assert registry[PlatformSource.HH]._request_semaphore is (
        registry[PlatformSource.HABR]._request_semaphore
    )
    assert registry[PlatformSource.HH]._request_semaphore._value == 5


def test_pipeline_revisits_vacancies_in_rolling_window_instead_of_filtering_known_ids():
    now = datetime.now(timezone.utc)
    vacancy = Vacancy(
        vacancyId="hh:12345",
        source=PlatformSource.HH,
        externalId="12345",
        url="https://hh.ru/vacancy/12345",
        title="Backend Developer",
        responsibilities="Updated description",
    )

    class Parser:
        source = PlatformSource.HH

        async def iter_vacancies(
            self, published_from, page_size, max_pages, *, select_details
        ):
            self.published_from = published_from
            self.page_size = page_size
            self.max_pages = max_pages
            yield vacancy

    class Repository:
        def __init__(self):
            self.saved = []
            self.checkpoint = now - timedelta(days=1)

        async def get_checkpoint(self, source):
            assert source is PlatformSource.HH
            return self.checkpoint

        async def upsert_vacancy(self, item, *, checked_at):
            self.saved.append(item)
            return True

        async def save_checkpoint(self, source, checked_at):
            assert source is PlatformSource.HH
            self.saved_checkpoint = checked_at

    parser = Parser()
    repository = Repository()
    config = make_config()
    result = asyncio.run(
        run_platform_pass(PlatformSource.HH, parser, repository, config)
    )

    assert result == {"source": "hh", "scanned": 1, "changed": 1}
    assert repository.saved == [vacancy]
    assert now - timedelta(days=7, seconds=5) <= parser.published_from
    assert parser.published_from <= now - timedelta(days=7, seconds=-5)
    assert repository.saved_checkpoint.tzinfo is not None


def test_all_sql_migrations_have_down_files_and_unique_versions():
    migrations = discover_migrations(ROOT / "infra" / "postgres" / "migrations")

    assert [int(m.version) for m in migrations] == list(range(len(migrations)))
    assert {"create_resumes", "resume_history", "create_parser_tables"} <= {
        m.name for m in migrations
    }
    assert all(migration.down_path.is_file() for migration in migrations)
    assert all(len(migration.checksum) == 64 for migration in migrations)


def test_parser_environment_contains_source_and_delivery_configuration():
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    config = make_config()

    assert config.event_type == "vacancy.upserted"
    assert config.kafka_topic == "vacancies.upserted.v1"
    assert "PARSER_HH_SEARCH_URL=" in env
    assert "PARSER_HABR_API_URL=https://career.habr.com/api/frontend/vacancies" in env
    assert "PARSER_MAX_CONCURRENT_REQUESTS=" in env
    assert "PARSER_EVENT_TYPE=vacancy.upserted" in env
    assert "PARSER_WORKING_HOUR" not in env
