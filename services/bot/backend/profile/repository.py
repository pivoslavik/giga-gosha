import asyncpg

from packages.runtime.db.config import DatabaseConfig
from packages.runtime.db.db import add_new_connection


class ProfileRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

    @classmethod
    async def connect(cls) -> "ProfileRepository":
        return cls(await add_new_connection(DatabaseConfig()))

    async def create_user(self, telegram_id: int) -> int:
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                user_id = await connection.fetchval(
                    """
                    INSERT INTO users (telegram_id)
                    VALUES ($1)
                    ON CONFLICT (telegram_id)
                    DO UPDATE SET telegram_id = EXCLUDED.telegram_id
                    RETURNING id
                    """,
                    telegram_id,
                )
                await connection.execute(
                    """
                    INSERT INTO user_settings (user_id)
                    VALUES ($1)
                    ON CONFLICT (user_id) DO NOTHING
                    """,
                    user_id,
                )
        return user_id

    async def get_settings(self, user_id: int):
        async with self.pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                SELECT
                    u.id AS user_id,
                    u.telegram_id,
                    s.specializations,
                    s.city,
                    s.willing_to_relocate,
                    s.preferred_schedules,
                    s.auto_apply_enabled,
                    s.settings_revision
                FROM users AS u
                JOIN user_settings AS s ON s.user_id = u.id
                WHERE u.id = $1
                """,
                user_id,
            )
        return dict(row) if row else None

    async def update_settings(self, user_id: int, settings) -> int:
        async with self.pool.acquire() as connection:
            revision = await connection.fetchval(
                """
                UPDATE user_settings
                SET
                    specializations = $2,
                    city = $3,
                    willing_to_relocate = $4,
                    preferred_schedules = $5,
                    auto_apply_enabled = $6,
                    settings_revision = settings_revision + 1,
                    updated_at = CURRENT_TIMESTAMP
                WHERE user_id = $1
                RETURNING settings_revision
                """,
                user_id,
                settings.specializations,
                settings.city,
                settings.willing_to_relocate,
                settings.preferred_schedules,
                settings.auto_apply_enabled,
            )
        if revision is None:
            raise LookupError("User settings not found")
        return revision

    async def close(self) -> None:
        await self.pool.close()
