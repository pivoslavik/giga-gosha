from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from services.migrations.runner import discover_migrations
from services.parser.config import ParserConfig
from services.parser.scheduler import next_run


ROOT = Path(__file__).resolve().parents[1]


def test_parser_runs_every_ten_minutes_inside_moscow_window():
    config = ParserConfig()
    now = datetime(2026, 12, 13, 9, 4, tzinfo=ZoneInfo("Europe/Moscow"))

    assert next_run(now, config) == datetime(
        2026, 12, 13, 9, 10, tzinfo=ZoneInfo("Europe/Moscow")
    )


def test_parser_waits_for_next_working_day_after_window():
    config = ParserConfig()
    now = datetime(2026, 12, 13, 19, 1, tzinfo=ZoneInfo("Europe/Moscow"))

    assert next_run(now, config) == datetime(
        2026, 12, 14, 9, 0, tzinfo=ZoneInfo("Europe/Moscow")
    )


def test_every_sql_migration_has_a_down_file_and_unique_version():
    migrations = discover_migrations(ROOT / "infra" / "migrations")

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
