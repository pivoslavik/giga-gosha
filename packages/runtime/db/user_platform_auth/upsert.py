import asyncpg

from .models import UserPlatformAuth


async def upsert_external_session_to_db(
    conn: asyncpg.Connection,
    auth: UserPlatformAuth,
) -> None:
    await conn.execute(
        """
        INSERT INTO user_platform_auth (
            user_id,
            source,
            credential_ref
        )
        VALUES ($1, $2, $3)
        ON CONFLICT (user_id, source)
        DO UPDATE SET
            credential_ref = EXCLUDED.credential_ref
        """,
        auth.user_id,
        auth.source.value,
        auth.credential_ref,
    )
