
from collections.abc import Callable
from uuid import uuid4

import asyncpg

from .models import ProfileSettings


class ProfileRepository:
    def __init__(self, pool: asyncpg.Pool):
        self.pool = pool

    async def create_user(self, telegram_user_id: int) -> str:
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                user_id = await connection.fetchval(
                    """
                    INSERT INTO users (user_id, telegram_user_id)
                    VALUES ($1, $2)
                    ON CONFLICT (telegram_user_id)
                    DO UPDATE SET telegram_user_id = EXCLUDED.telegram_user_id
                    RETURNING user_id
                    """,
                    f"user-{uuid4()}",
                    telegram_user_id,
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

    async def get_settings(
        self,
        user_id: str,
    ) -> ProfileSettings | None:
        async with self.pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                SELECT
                    u.user_id,
                    u.telegram_user_id,
                    s.specializations,
                    s.city,
                    s.willing_to_relocate,
                    s.preferred_schedules,
                    s.auto_apply_enabled,
                    s.settings_revision
                FROM users AS u
                JOIN user_settings AS s ON s.user_id = u.user_id
                WHERE u.user_id = $1
                """,
                user_id,
            )

        if row is None:
            return None

        return self._row_to_settings(row)

    async def get_settings_by_telegram_id(
        self,
        telegram_user_id: int,
    ) -> ProfileSettings | None:
        async with self.pool.acquire() as connection:
            row = await connection.fetchrow(
                """
                SELECT
                    u.user_id,
                    u.telegram_user_id,
                    s.specializations,
                    s.city,
                    s.willing_to_relocate,
                    s.preferred_schedules,
                    s.auto_apply_enabled,
                    s.settings_revision
                FROM users AS u
                JOIN user_settings AS s ON s.user_id = u.user_id
                WHERE u.telegram_user_id = $1
                """,
                telegram_user_id,
            )

        if row is None:
            return None

        return self._row_to_settings(row)

    @staticmethod
    def _row_to_settings(row: asyncpg.Record) -> ProfileSettings:
        return ProfileSettings(
            user_id=row["user_id"],
            telegram_user_id=row["telegram_user_id"],
            specializations=list(row["specializations"]),
            city=row["city"],
            willing_to_relocate=row["willing_to_relocate"],
            preferred_schedules=list(row["preferred_schedules"]),
            auto_apply_enabled=row["auto_apply_enabled"],
            settings_revision=row["settings_revision"],
        )

    async def save_settings(self, settings: ProfileSettings) -> int:
        async with self.pool.acquire() as connection:
            revision = await connection.fetchval(
                """
                INSERT INTO user_settings (
                    user_id,
                    specializations,
                    city,
                    willing_to_relocate,
                    preferred_schedules,
                    auto_apply_enabled
                )
                VALUES ($1, $2, $3, $4, $5, $6)
                ON CONFLICT (user_id)
                DO UPDATE SET
                    specializations = EXCLUDED.specializations,
                    city = EXCLUDED.city,
                    willing_to_relocate = EXCLUDED.willing_to_relocate,
                    preferred_schedules = EXCLUDED.preferred_schedules,
                    auto_apply_enabled = EXCLUDED.auto_apply_enabled,
                    settings_revision =
                        user_settings.settings_revision +
                        CASE WHEN
                            user_settings.specializations
                                IS DISTINCT FROM EXCLUDED.specializations
                            OR user_settings.city
                                IS DISTINCT FROM EXCLUDED.city
                            OR user_settings.willing_to_relocate
                                IS DISTINCT FROM EXCLUDED.willing_to_relocate
                            OR user_settings.preferred_schedules
                                IS DISTINCT FROM EXCLUDED.preferred_schedules
                            OR user_settings.auto_apply_enabled
                                IS DISTINCT FROM EXCLUDED.auto_apply_enabled
                        THEN 1 ELSE 0 END,
                    updated_at = CASE WHEN
                        user_settings.specializations
                            IS DISTINCT FROM EXCLUDED.specializations
                        OR user_settings.city
                            IS DISTINCT FROM EXCLUDED.city
                        OR user_settings.willing_to_relocate
                            IS DISTINCT FROM EXCLUDED.willing_to_relocate
                        OR user_settings.preferred_schedules
                            IS DISTINCT FROM EXCLUDED.preferred_schedules
                        OR user_settings.auto_apply_enabled
                            IS DISTINCT FROM EXCLUDED.auto_apply_enabled
                    THEN CURRENT_TIMESTAMP
                    ELSE user_settings.updated_at END
                RETURNING settings_revision
                """,
                settings.user_id,
                settings.specializations,
                settings.city,
                settings.willing_to_relocate,
                settings.preferred_schedules,
                settings.auto_apply_enabled,
            )

        return revision

    async def mutate_settings(
        self,
        telegram_user_id: int,
        mutation: Callable[[ProfileSettings], None],
    ) -> ProfileSettings | None:
        async with self.pool.acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    SELECT
                        u.user_id,
                        u.telegram_user_id,
                        s.specializations,
                        s.city,
                        s.willing_to_relocate,
                        s.preferred_schedules,
                        s.auto_apply_enabled,
                        s.settings_revision
                    FROM users AS u
                    JOIN user_settings AS s ON s.user_id = u.user_id
                    WHERE u.telegram_user_id = $1
                    FOR UPDATE OF s
                    """,
                    telegram_user_id,
                )

                if row is None:
                    return None

                settings = self._row_to_settings(row)

                mutation(settings)

                revision = await self._save_locked_settings(
                    connection,
                    settings,
                )

                settings.settings_revision = revision

                return settings

    async def _save_locked_settings(
        self,
        connection: asyncpg.Connection,
        settings: ProfileSettings,
    ) -> int:
        revision = await connection.fetchval(
            """
            UPDATE user_settings
            SET
                specializations = $2,
                city = $3,
                willing_to_relocate = $4,
                preferred_schedules = $5,
                auto_apply_enabled = $6,
                settings_revision = settings_revision +
                    CASE WHEN
                        specializations IS DISTINCT FROM $2
                        OR city IS DISTINCT FROM $3
                        OR willing_to_relocate IS DISTINCT FROM $4
                        OR preferred_schedules IS DISTINCT FROM $5
                        OR auto_apply_enabled IS DISTINCT FROM $6
                    THEN 1 ELSE 0 END,
                updated_at = CASE WHEN
                    specializations IS DISTINCT FROM $2
                    OR city IS DISTINCT FROM $3
                    OR willing_to_relocate IS DISTINCT FROM $4
                    OR preferred_schedules IS DISTINCT FROM $5
                    OR auto_apply_enabled IS DISTINCT FROM $6
                THEN CURRENT_TIMESTAMP
                ELSE updated_at END
            WHERE user_id = $1
            RETURNING settings_revision
            """,
            settings.user_id,
            settings.specializations,
            settings.city,
            settings.willing_to_relocate,
            settings.preferred_schedules,
            settings.auto_apply_enabled,
        )

        return revision
