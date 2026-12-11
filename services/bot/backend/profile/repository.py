import asyncpg

from services.bot.backend.profile.models import ProfileSettings


class ProfileRepository:
    def __init__(self, pool: asyncpg.Pool) -> None:
        self.pool = pool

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

    async def get_user_id(self, telegram_id: int) -> int | None:
        async with self.pool.acquire() as connection:
            return await connection.fetchval(
                "SELECT id FROM users WHERE telegram_id = $1",
                telegram_id,
            )

    async def get_profile(self, user_id: int) -> dict | None:
        async with self.pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                SELECT
                    users.id AS user_id,
                    users.telegram_id AS telegram_user_id,
                    settings.specializations,
                    settings.city,
                    settings.willing_to_relocate,
                    settings.preferred_schedules,
                    settings.auto_apply_enabled,
                    settings.settings_revision
                FROM users
                JOIN user_settings AS settings ON settings.user_id = users.id
                WHERE users.id = $1
                """,
                user_id,
            )
        return dict(row) if row is not None else None

    async def update_profile(self, profile: ProfileSettings) -> int:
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
                profile.user_id,
                [item.value for item in profile.specializations],
                profile.city,
                profile.willing_to_relocate,
                [item.value for item in profile.preferred_schedules],
                profile.auto_apply_enabled,
            )
        if revision is None:
            raise LookupError("User settings not found")
        return revision
