"""Recognize schemas previously installed by docker-entrypoint-initdb.d."""

from uuid import uuid4

# Versions 0..8 in main. The parser preview also used 7, before resume upload.
MILESTONES = (
    "users",
    "external_sessions",
    "browser_jobs",
    "applications",
    "application_notification_outbox",
    "application_notifications",
    "user_settings",
    "resume_to_user",
    "uq_resume_to_user_active_platform_idx",
)


async def _schema(connection):
    # Compare definitions with the same SQL replayed in an isolated schema.
    return await connection.fetch("""
        SELECT c.relname, a.attname AS name, format_type(a.atttypid, a.atttypmod) AS definition,
               a.attnotnull AS required
        FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid
        WHERE c.relnamespace=current_schema()::regnamespace
          AND c.relkind='r' AND c.relname <> 'schema_migrations'
          AND a.attnum>0 AND NOT a.attisdropped
        UNION ALL
        SELECT c.relname, k.conname, pg_get_constraintdef(k.oid), false
        FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
        WHERE c.relnamespace=current_schema()::regnamespace AND c.relname <> 'schema_migrations'
        UNION ALL
        SELECT tablename, indexname, replace(indexdef, quote_ident(current_schema()) || '.', ''), false
        FROM pg_indexes WHERE schemaname=current_schema() AND tablename <> 'schema_migrations'
        UNION ALL
        SELECT t.typname, e.enumlabel, e.enumsortorder::text, false
        FROM pg_enum e JOIN pg_type t ON t.oid=e.enumtypid
        WHERE t.typnamespace=current_schema()::regnamespace
        ORDER BY 1,2,3,4
        """)


async def detect_legacy_versions(connection, migrations):
    existing = await _schema(connection)
    relations = {row["relname"] for row in existing} | {row["name"] for row in existing}
    if "users" not in relations:
        return []
    last = max(i for i, marker in enumerate(MILESTONES) if marker in relations)
    versions = [m for m in migrations if int(m.version) <= last]
    if "parser_checkpoints" in relations:
        versions.append(next(m for m in migrations if m.name == "create_parser_tables"))

    scratch = "migration_check_" + uuid4().hex
    transaction = connection.transaction()
    await transaction.start()
    try:
        await connection.execute(f"CREATE SCHEMA {scratch}")
        await connection.execute(f"SET LOCAL search_path TO {scratch}")
        for migration in versions:
            await connection.execute(migration.up_path.read_text(encoding="utf-8"))
        if existing != await _schema(connection):
            raise ValueError(
                "Unrecognized legacy schema, refusing to mark migrations as applied"
            )
    finally:
        await transaction.rollback()
    return versions
