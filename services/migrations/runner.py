from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .legacy import detect_legacy_versions

if TYPE_CHECKING:
    import asyncpg

logger = logging.getLogger(__name__)
MIGRATION_PATTERN = re.compile(r"^(?P<version>\d{6})_(?P<name>[a-z0-9_]+)\.up\.sql$")
LOCK_NAMESPACE = 194665
LOCK_ID = 1


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    up_path: Path
    down_path: Path

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.up_path.read_bytes()).hexdigest()


class MigrationError(RuntimeError):
    pass


def discover_migrations(directory: Path) -> list[Migration]:
    migrations = []
    for path in sorted(directory.glob("*.up.sql")):
        match = MIGRATION_PATTERN.match(path.name)
        if not match:
            raise MigrationError(f"Invalid migration filename: {path.name}")
        down_path = path.with_name(path.name.replace(".up.sql", ".down.sql"))
        if not down_path.is_file():
            raise MigrationError(f"Missing rollback file for {path.name}")
        migrations.append(
            Migration(
                version=match.group("version"),
                name=match.group("name"),
                up_path=path,
                down_path=down_path,
            )
        )
    versions = [migration.version for migration in migrations]
    if len(versions) != len(set(versions)):
        raise MigrationError("Duplicate migration version")
    return migrations


async def migrate_up(connection: asyncpg.Connection, directory: Path) -> list[str]:
    await connection.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            checksum TEXT NOT NULL,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        )
        """)
    migrations = discover_migrations(directory)
    async with connection.transaction():
        if not await connection.fetchval(
            "SELECT EXISTS (SELECT FROM schema_migrations)"
        ):
            legacy = await detect_legacy_versions(connection, migrations)
            for migration in legacy:
                await connection.execute(
                    "INSERT INTO schema_migrations (version, name, checksum) VALUES ($1, $2, $3)",
                    migration.version,
                    migration.name,
                    migration.checksum,
                )
        # The preview branch applied this exact SQL as 000007. Move its
        # tracking entry only if both the name and checksum still match.
        for migration in migrations:
            if migration.name == "create_parser_tables":
                await connection.execute(
                    """UPDATE schema_migrations SET version = $1
                       WHERE version = '000007' AND name = $2 AND checksum = $3""",
                    migration.version,
                    migration.name,
                    migration.checksum,
                )

    applied = await connection.fetch(
        "SELECT version, checksum FROM schema_migrations ORDER BY version"
    )
    applied_by_version = {row["version"]: row["checksum"] for row in applied}
    completed = []
    available_versions = {migration.version for migration in migrations}
    missing_files = set(applied_by_version) - available_versions
    if missing_files:
        versions = ", ".join(sorted(missing_files))
        raise MigrationError(
            f"Applied migration files are missing from the repository: {versions}"
        )

    for migration in migrations:
        previous_checksum = applied_by_version.get(migration.version)
        if previous_checksum:
            if previous_checksum != migration.checksum:
                raise MigrationError(
                    f"Applied migration {migration.version} has changed; "
                    "create a new migration"
                )
            continue

        sql = migration.up_path.read_text(encoding="utf-8")
        async with connection.transaction():
            await connection.execute(sql)
            await connection.execute(
                """
                INSERT INTO schema_migrations (version, name, checksum)
                VALUES ($1, $2, $3)
                """,
                migration.version,
                migration.name,
                migration.checksum,
            )
        logger.info("Applied migration %s_%s", migration.version, migration.name)
        completed.append(migration.version)
    return completed


async def migrate_down(
    connection: asyncpg.Connection, directory: Path, version: str
) -> None:
    migrations = discover_migrations(directory)
    latest = await connection.fetchrow(
        "SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1"
    )
    if not latest or latest["version"] != version:
        raise MigrationError("Only the latest applied migration can be rolled back")
    migration = next((item for item in migrations if item.version == version), None)
    if migration is None:
        raise MigrationError(f"Unknown migration version: {version}")
    applied_checksum = await connection.fetchval(
        "SELECT checksum FROM schema_migrations WHERE version = $1", version
    )
    if applied_checksum != migration.checksum:
        raise MigrationError(
            f"Applied migration {version} has changed; refusing to roll it back"
        )
    async with connection.transaction():
        await connection.execute(migration.down_path.read_text(encoding="utf-8"))
        await connection.execute(
            "DELETE FROM schema_migrations WHERE version = $1", version
        )
    logger.info("Rolled back migration %s_%s", migration.version, migration.name)


async def run_migrations(
    dsn: str, directory: Path, down: str | None = None
) -> list[str]:
    import asyncpg

    connection = await asyncpg.connect(dsn=dsn, timeout=30)
    try:
        await connection.execute(
            "SELECT pg_advisory_lock($1, $2)", LOCK_NAMESPACE, LOCK_ID
        )
        if down:
            await migrate_down(connection, directory, down)
            return []
        return await migrate_up(connection, directory)
    finally:
        try:
            await connection.execute(
                "SELECT pg_advisory_unlock($1, $2)", LOCK_NAMESPACE, LOCK_ID
            )
        finally:
            await connection.close()
