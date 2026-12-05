import asyncpg

from .models import PlatformSource, UserPlatformAuth


async def get_external_session_by_user_id_and_source(
    conn: asyncpg.Connection,
    user_id: int,
    source: PlatformSource,
) -> UserPlatformAuth | None:
    row = await conn.fetchrow(
        """
        SELECT user_id, source, credential_ref
        FROM user_platform_auth
        WHERE user_id = $1 AND source = $2
        """,
        user_id,
        source.value,
    )
    return UserPlatformAuth.model_validate(dict(row)) if row else None


async def get_external_sessions_by_user_id(
    conn: asyncpg.Connection, user_id: int
) -> list[UserPlatformAuth]:
    rows = await conn.fetch(
        """
        SELECT user_id, source, credential_ref
        FROM user_platform_auth
        WHERE user_id = $1
        """,
        user_id,
    )
    return [UserPlatformAuth.model_validate(dict(rows)) for row in rows]
