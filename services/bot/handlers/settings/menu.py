from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from packages.contracts.profile import SCHEDULES, SPECIALIZATIONS
from services.bot.backend.profile.service import ProfileService
from services.bot.handlers.settings.common import (
    create_options_keyboard,
    create_settings_keyboard,
    edit_message,
    format_settings,
    owned_settings,
    settings_for_telegram_user,
)


def create_menu_router(profile_service: ProfileService) -> Router:
    router = Router()

    @router.message(Command("settings"))
    async def show_settings(message: Message) -> None:
        settings = await settings_for_telegram_user(
            profile_service,
            message.from_user.id,
        )
        await message.answer(
            format_settings(settings),
            reply_markup=create_settings_keyboard(settings),
            parse_mode="HTML",
        )

    @router.callback_query(F.data.startswith("settings:refresh:"))
    async def refresh_settings(callback) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        settings = await owned_settings(
            profile_service,
            user_id,
            callback.from_user.id,
        )
        await edit_message(
            callback,
            format_settings(settings),
            create_settings_keyboard(settings),
        )
        await callback.answer()

    @router.callback_query(F.data.startswith("settings:specializations:"))
    async def show_specializations(callback) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        settings = await owned_settings(
            profile_service,
            user_id,
            callback.from_user.id,
        )
        keyboard = create_options_keyboard(
            SPECIALIZATIONS,
            settings.specializations,
            "spec",
            user_id,
        )
        await edit_message(
            callback,
            "💻 <b>Выбери направления поиска</b>\n\n"
            "Можно выбрать несколько вариантов.",
            keyboard,
        )
        await callback.answer()

    @router.callback_query(F.data.startswith("settings:schedules:"))
    async def show_schedules(callback) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        settings = await owned_settings(
            profile_service,
            user_id,
            callback.from_user.id,
        )
        keyboard = create_options_keyboard(
            SCHEDULES,
            settings.preferred_schedules,
            "schedule",
            user_id,
        )
        await edit_message(
            callback,
            "🕒 <b>Выбери предпочтительный график</b>\n\n"
            "Если ничего не выбрано, подходят вакансии с любым графиком.",
            keyboard,
        )
        await callback.answer()

    return router
