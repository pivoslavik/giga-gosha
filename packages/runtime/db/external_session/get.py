import asyncpg

from packages.platforms import PlatformSource

from .models import ExternalSession


async def get_external_session_by_user_id_and_source(
    conn: asyncpg.Connection,
    user_id: int,
    source: PlatformSource,
) -> ExternalSession | None:
    row = await conn.fetchrow(
        """
        SELECT user_id, source, credential_ref
        FROM external_sessions
        WHERE user_id = $1 AND source = $2
        """,
        user_id,
        source.value,
    )
    return ExternalSession.model_validate(dict(row)) if row else None


async def get_external_sessions_by_user_id(
    conn: asyncpg.Connection, user_id: int
) -> list[ExternalSession]:
    rows = await conn.fetch(
        """
        SELECT user_id, source, credential_ref
        FROM external_sessions
        WHERE user_id = $1
        """,
        user_id,
    )
    return [ExternalSession.model_validate(dict(row)) for row in rows]
