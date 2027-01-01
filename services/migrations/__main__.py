import argparse
import asyncio
import logging
from pathlib import Path

from packages.runtime.db.config import DatabaseConfig
from .runner import run_migrations

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


async def main(down: str | None = None) -> None:
    config = DatabaseConfig()
    directory = (
        Path(__file__).resolve().parents[2] / "infra" / "postgres" / "migrations"
    )
    applied = await run_migrations(config.dsn, directory, down=down)
    if applied:
        logging.info("Applied %s migration(s): %s", len(applied), ", ".join(applied))
    elif down:
        logging.info("Migration %s rolled back", down)
    else:
        logging.info("Database schema is up to date")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Apply or roll back PostgreSQL migrations"
    )
    parser.add_argument(
        "--down", metavar="VERSION", help="roll back the latest migration"
    )
    arguments = parser.parse_args()
    asyncio.run(main(arguments.down))
