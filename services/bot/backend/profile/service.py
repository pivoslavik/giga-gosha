
from collections.abc import Callable

from .models import ProfileSettings
from .repository import ProfileRepository
from packages.contracts.profile import SPECIALIZATIONS, SCHEDULES


class ProfileService:
    def __init__(self, repository: ProfileRepository):
        self.repository = repository

    async def register_user(
        self,
        telegram_user_id: int,
    ) -> ProfileSettings:
        user_id = await self.repository.create_user(telegram_user_id)

        settings = await self.repository.get_settings(user_id)

        if settings is None:
            raise RuntimeError(
                f"Не удалось получить профиль пользователя {user_id}"
            )

        return settings

    async def get_settings(
        self,
        telegram_user_id: int,
    ) -> ProfileSettings | None:
        return await self.repository.get_settings_by_telegram_id(
            telegram_user_id
        )

    def _validate_settings(self, settings: ProfileSettings) -> None:
        unknown_specializations = (
            set(settings.specializations) - SPECIALIZATIONS.keys()
        )

        if unknown_specializations:
            raise ValueError(
                "Неизвестные направления: "
                + ", ".join(sorted(unknown_specializations))
            )

        unknown_schedules = (
            set(settings.preferred_schedules) - SCHEDULES.keys()
        )

        if unknown_schedules:
            raise ValueError(
                "Неизвестные графики: "
                + ", ".join(sorted(unknown_schedules))
            )

        if len(settings.specializations) != len(set(settings.specializations)):
            raise ValueError("Направления не должны повторяться")

        if len(settings.preferred_schedules) != len(set(settings.preferred_schedules)):
            raise ValueError("Графики не должны повторяться")

        if settings.auto_apply_enabled:
            if not settings.specializations:
                settings.auto_apply_enabled = False
            else:
                settings.validate_for_search()

    async def update_settings(
        self,
        settings: ProfileSettings,
    ) -> int:
        self._validate_settings(settings)

        revision = await self.repository.save_settings(settings)
        settings.settings_revision = revision

        return revision

    async def mutate_settings(
        self,
        telegram_user_id: int,
        mutation: Callable[[ProfileSettings], None],
    ) -> ProfileSettings:
        def apply_mutation(settings: ProfileSettings) -> None:
            mutation(settings)
            self._validate_settings(settings)

        result = await self.repository.mutate_settings(
            telegram_user_id,
            apply_mutation,
        )

        if result is None:
            await self.register_user(telegram_user_id)

            result = await self.repository.mutate_settings(
                telegram_user_id,
                apply_mutation,
            )

        if result is None:
            raise RuntimeError(
                "Не удалось изменить настройки пользователя"
            )

        return result

    async def get_ml_payload(
        self,
        telegram_user_id: int,
    ) -> dict | None:
        settings = await self.get_settings(telegram_user_id)

        if settings is None:
            return None

        return settings.to_ml_payload()
