from services.bot.backend.profile.models import ProfileSettings
from services.bot.backend.profile.repository import ProfileRepository


class ProfileService:
    def __init__(self, repository: ProfileRepository) -> None:
        self.repository = repository

    async def register_user(self, telegram_id: int) -> ProfileSettings:
        user_id = await self.repository.create_user(telegram_id)
        return await self.get_profile(user_id)

    async def get_user_id(self, telegram_id: int) -> int | None:
        return await self.repository.get_user_id(telegram_id)

    async def get_profile(self, user_id: int) -> ProfileSettings:
        data = await self.repository.get_profile(user_id)
        if data is None:
            raise LookupError("User profile not found")
        return ProfileSettings(**data)

    async def update_profile(self, profile: ProfileSettings) -> ProfileSettings:
        validated = ProfileSettings.model_validate(profile.model_dump())
        revision = await self.repository.update_profile(validated)
        validated.settings_revision = revision
        return validated

    async def get_ml_payload(self, user_id: int) -> dict:
        profile = await self.get_profile(user_id)
        return profile.to_ml_payload()
