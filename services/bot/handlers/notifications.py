import re
from datetime import time

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from packages.runtime.timezone import TIMEZONE_LABEL
from services.bot.backend.profile.service import ProfileService
from services.bot.features.notifications.repository import NotificationsRepository


class NotificationSettingsStates(StatesGroup):
    waiting_for_start = State()
    waiting_for_end = State()


def settings_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Изменить начало",
                    callback_data="notification_settings:start",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Изменить конец",
                    callback_data="notification_settings:end",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Сбросить на 09:00–19:00",
                    callback_data="notification_settings:reset",
                )
            ],
        ]
    )


def format_settings(window_start: time, window_end: time) -> str:
    start = window_start.strftime("%H:%M")
    end = window_end.strftime("%H:%M")
    return (
        "🔔 <b>Настройки уведомлений</b>\n\n"
        f"Время доставки ({TIMEZONE_LABEL}): <b>{start}–{end}</b>\n"
        "Начало включено, конец не включён. "
        "Можно задать интервал через полночь, например 23:00–07:00."
    )


def setup_notifications_handler(
    profile_service: ProfileService,
    repository: NotificationsRepository,
) -> Router:
    router = Router(name="notification_settings")

    async def show(message: Message, user_id: int | None = None) -> None:
        if user_id is None:
            user_id = await profile_service.get_user_id(message.from_user.id)
        if user_id is None:
            await message.answer("Сначала запусти бота командой /start.")
            return
        window_start, window_end = await repository.get_settings(user_id)
        await message.answer(
            format_settings(window_start, window_end),
            reply_markup=settings_keyboard(),
            parse_mode="HTML",
        )

    @router.message(Command("notifications"))
    @router.message(F.text == "Уведомления")
    async def open_settings(message: Message, state: FSMContext) -> None:
        if message.chat.type != "private":
            await message.answer("Откройте бота в личном чате.")
            return
        await state.clear()
        await show(message)

    @router.callback_query(F.data == "notification_settings:start")
    async def change_start(callback: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        await state.set_state(NotificationSettingsStates.waiting_for_start)
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "Введи время начала в формате ЧЧ:ММ, например 09:00."
            )
        await callback.answer()

    @router.callback_query(F.data == "notification_settings:end")
    async def change_end(callback: CallbackQuery, state: FSMContext) -> None:
        await state.clear()
        await state.set_state(NotificationSettingsStates.waiting_for_end)
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "Введи время окончания в формате ЧЧ:ММ, например 19:00."
            )
        await callback.answer()

    @router.callback_query(F.data == "notification_settings:reset")
    async def reset_settings(callback: CallbackQuery, state: FSMContext) -> None:
        user_id = await profile_service.get_user_id(callback.from_user.id)
        if user_id is None:
            await callback.answer("Сначала запусти /start.", show_alert=True)
            return
        await repository.update_settings(user_id, time(9, 0), time(19, 0))
        await state.clear()
        await callback.answer("Время уведомлений сброшено.")
        if isinstance(callback.message, Message):
            await show(callback.message, user_id=user_id)

    @router.message(
        NotificationSettingsStates.waiting_for_start,
        F.text,
    )
    async def receive_start(message: Message, state: FSMContext) -> None:
        value = (message.text or "").strip()
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
            await message.answer("Неверный формат. Введи время как ЧЧ:ММ.")
            return
        user_id = await profile_service.get_user_id(message.from_user.id)
        if user_id is None:
            await state.clear()
            await message.answer("Сначала запусти бота командой /start.")
            return
        _, window_end = await repository.get_settings(user_id)
        window_start = time.fromisoformat(value)
        if window_start == window_end:
            await message.answer("Начало и конец не могут совпадать.")
            return
        await repository.update_settings(user_id, window_start, window_end)
        await state.clear()
        await show(message, user_id=user_id)

    @router.message(
        NotificationSettingsStates.waiting_for_end,
        F.text,
    )
    async def receive_end(message: Message, state: FSMContext) -> None:
        value = (message.text or "").strip()
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
            await message.answer("Неверный формат. Введи время как ЧЧ:ММ.")
            return
        user_id = await profile_service.get_user_id(message.from_user.id)
        if user_id is None:
            await state.clear()
            await message.answer("Сначала запусти бота командой /start.")
            return
        window_start, _ = await repository.get_settings(user_id)
        window_end = time.fromisoformat(value)
        if window_start == window_end:
            await message.answer("Начало и конец не могут совпадать.")
            return
        await repository.update_settings(user_id, window_start, window_end)
        await state.clear()
        await show(message, user_id=user_id)

    return router
