from aiogram import F, Router
from aiogram.types import CallbackQuery
from pydantic import ValidationError

from services.bot.backend.profile.service import ProfileService
from services.bot.handlers.settings.common import (
    create_settings_keyboard,
    edit_message,
    format_settings,
    owned_settings,
)


def create_toggles_router(profile_service: ProfileService) -> Router:
    router = Router()

    @router.callback_query(F.data.startswith("settings:relocation:"))
    async def toggle_relocation(callback: CallbackQuery) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        settings = await owned_settings(
            profile_service,
            user_id,
            callback.from_user.id,
        )
        settings.willing_to_relocate = not settings.willing_to_relocate
        settings = await profile_service.update_profile(settings)
        await edit_message(
            callback,
            format_settings(settings),
            create_settings_keyboard(settings),
        )
        await callback.answer("Настройки переезда сохранены")

    @router.callback_query(F.data.startswith("settings:auto_apply:"))
    async def toggle_auto_apply(callback: CallbackQuery) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        settings = await owned_settings(
            profile_service,
            user_id,
            callback.from_user.id,
        )
        try:
            settings.auto_apply_enabled = not settings.auto_apply_enabled
            settings = await profile_service.update_profile(settings)
        except ValidationError:
            await callback.answer(
                "Select a specialization and city first.",
                show_alert=True,
            )
            return

        await edit_message(
            callback,
            format_settings(settings),
            create_settings_keyboard(settings),
        )
        await callback.answer("Настройки автооткликов сохранены")

    return router
