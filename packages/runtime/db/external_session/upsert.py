import asyncpg

from .models import ExternalSession


async def upsert_external_session_to_db(
    conn: asyncpg.Connection,
    session: ExternalSession,
) -> None:
    await conn.execute(
        """
        INSERT INTO external_sessions (
            user_id,
            source,
            credential_ref
        )
        VALUES ($1, $2, $3)
        ON CONFLICT (user_id, source)
        DO UPDATE SET
            credential_ref = EXCLUDED.credential_ref
        """,
        session.user_id,
        session.source.value,
        session.credential_ref,
    )
