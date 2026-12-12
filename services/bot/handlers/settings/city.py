from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from services.bot.backend.profile.service import ProfileService
from services.bot.handlers.settings.common import (
    SettingsStates,
    create_settings_keyboard,
    format_settings,
    owned_settings,
)


def create_city_router(profile_service: ProfileService) -> Router:
    router = Router()

    @router.callback_query(F.data.startswith("settings:city:cancel:"))
    async def cancel_city_callback(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        await state.clear()
        settings = await owned_settings(
            profile_service,
            user_id,
            callback.from_user.id,
        )
        if isinstance(callback.message, Message):
            await callback.message.edit_text(
                "❌ Ввод города отменён.\n\n" + format_settings(settings),
                reply_markup=create_settings_keyboard(settings),
                parse_mode="HTML",
            )
        await callback.answer("Ввод отменён")

    @router.callback_query(F.data.startswith("settings:city:"))
    async def edit_city(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        await owned_settings(
            profile_service,
            user_id,
            callback.from_user.id,
        )
        await state.set_state(SettingsStates.waiting_for_city)
        await state.update_data(user_id=user_id)
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="❌ Отменить ввод",
                        callback_data=f"settings:city:cancel:{user_id}",
                    )
                ]
            ]
        )
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "🏙 Напиши название города:",
                reply_markup=keyboard,
            )
        await callback.answer()

    @router.message(SettingsStates.waiting_for_city, Command("cancel"))
    async def cancel_city_message(
        message: Message,
        state: FSMContext,
    ) -> None:
        data = await state.get_data()
        user_id = data.get("user_id")
        await state.clear()
        settings = await owned_settings(
            profile_service,
            user_id,
            message.from_user.id,
        )
        await message.answer(
            "❌ Ввод города отменён.\n\n" + format_settings(settings),
            reply_markup=create_settings_keyboard(settings),
            parse_mode="HTML",
        )

    @router.message(SettingsStates.waiting_for_city)
    async def save_city(message: Message, state: FSMContext) -> None:
        city = (message.text or "").strip()
        if not city:
            await message.answer("City name cannot be empty.")
            return

        data = await state.get_data()
        user_id = data["user_id"]
        settings = await owned_settings(
            profile_service,
            user_id,
            message.from_user.id,
        )
        settings.city = city
        settings = await profile_service.update_profile(settings)
        await state.clear()
        await message.answer(
            format_settings(settings),
            reply_markup=create_settings_keyboard(settings),
            parse_mode="HTML",
        )

    return router
