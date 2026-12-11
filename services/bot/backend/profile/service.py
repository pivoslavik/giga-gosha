from services.bot.backend.profile.models import ProfileSettings
from services.bot.backend.profile.repository import ProfileRepository


class ProfileService:
    def __init__(self, repository: ProfileRepository) -> None:
        self.repository = repository

    async def register_user(self, telegram_id: int) -> ProfileSettings:
        user_id = await self.repository.create_user(telegram_id)
        return await self.get_settings(user_id)

    async def get_settings(self, user_id: int) -> ProfileSettings:
        data = await self.repository.get_settings(user_id)
        if data is None:
            raise LookupError("User profile not found")
        return ProfileSettings(**data)

    async def update_settings(self, settings: ProfileSettings) -> ProfileSettings:
        if settings.auto_apply_enabled:
            settings.validate_for_search()
        revision = await self.repository.update_settings(
            settings.user_id,
            settings,
        )
        settings.settings_revision = revision
        return settings

    async def get_ml_payload(self, user_id: int) -> dict:
        settings = await self.get_settings(user_id)
        return settings.to_ml_payload()
