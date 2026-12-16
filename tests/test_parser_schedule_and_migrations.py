import asyncio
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
        publish_retry_interval_seconds=3600,
        publish_error_retry_seconds=60,
        publish_lease_seconds=120,
    )


def test_parser_runs_every_ten_minutes_without_working_hours_window():
    config = make_config()
    scheduler = (ROOT / "services/parser/scheduler.py").read_text(encoding="utf-8")

    assert config.interval_seconds == 600
    assert "working_hour" not in scheduler
    assert "datetime.now" not in scheduler
    assert "asyncio.sleep(delay)" in scheduler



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

        async def iter_vacancies(self, published_from, page_size, max_pages):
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

        async def upsert_vacancy(self, item):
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

    assert len(migrations) == 8
    assert [migration.version for migration in migrations] == [
        "000000",
        "000001",
        "000002",
        "000003",
        "000004",
        "000005",
        "000006",
        "000007",
    ]
    assert all(migration.down_path.is_file() for migration in migrations)
    assert all(len(migration.checksum) == 64 for migration in migrations)


def test_parser_migration_uses_concrete_columns_and_stable_publish_event_id():
    migration = (
        ROOT / "infra/postgres/migrations/000007_create_parser_tables.up.sql"
    ).read_text(encoding="utf-8")

    for column in (
        "external_id",
        "url",
        "title",
        "responsibilities",
        "published_at",
        "city",
        "work_format",
        "schedule",
        "last_updated_at",
        "is_shipped",
        "pending_event_id",
        "event_occurred_at",
    ):
        assert column in migration
    assert "UNIQUE (source, external_id)" in migration
    assert "last_successful_check_at" in migration
    assert "payload JSONB" not in migration
    assert "CREATE TABLE parser_checkpoints" in migration
    assert "UNIQUE (user_id, vacancy_id)" in migration


def test_existing_schema_keeps_required_uniqueness_constraints():
    migrations = ROOT / "infra/postgres/migrations"
    external_sessions = (migrations / "000001_create_external_sessions.up.sql").read_text(
        encoding="utf-8"
    )
    browser_jobs = (migrations / "000002_create_browser_jobs.up.sql").read_text(
        encoding="utf-8"
    )
    applications = (migrations / "000003_create_applications.up.sql").read_text(
        encoding="utf-8"
    )

    assert "PRIMARY KEY (user_id, source)" in external_sessions
    assert "id UUID PRIMARY KEY" in browser_jobs
    assert "dispatch_id UUID PRIMARY KEY" in applications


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


def test_application_repository_matches_source_prefixed_unique_key():
    migration = (
        ROOT / "infra/postgres/migrations/000007_create_parser_tables.up.sql"
    ).read_text(encoding="utf-8")
    repository = (ROOT / "packages/applications/repository.py").read_text(
        encoding="utf-8"
    )

    assert "UNIQUE (user_id, vacancy_id)" in migration
    assert "ON CONFLICT (user_id, vacancy_id) DO NOTHING" in repository
    assert "ON CONFLICT (user_id, source, vacancy_id) DO NOTHING" not in repository
