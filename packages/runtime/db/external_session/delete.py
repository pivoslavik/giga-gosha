import asyncpg

from packages.platforms import PlatformSource


async def delete_external_session_from_db(
    conn: asyncpg.Connection,
    user_id: int,
    source: PlatformSource,
) -> None:
    await conn.execute(
        """
        DELETE FROM external_sessions
        WHERE user_id = $1 AND source = $2
        """,
        user_id,
        source.value,
    )
