import html

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiogram.fsm.state import State, StatesGroup

from packages.contracts.profile import SCHEDULES, SPECIALIZATIONS
from services.bot.backend.profile.models import ProfileSettings
from services.bot.backend.profile.service import ProfileService


class SettingsStates(StatesGroup):
    waiting_for_city = State()


def create_settings_keyboard(settings: ProfileSettings) -> InlineKeyboardMarkup:
    user_id = settings.user_id
    rows = [
        [
            InlineKeyboardButton(
                text="💻 Направления",
                callback_data=f"settings:specializations:{user_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text="🕒 График работы",
                callback_data=f"settings:schedules:{user_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text="🏙 Изменить город",
                callback_data=f"settings:city:{user_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text=(
                    "✅ Готов к переезду"
                    if settings.willing_to_relocate
                    else "❌ Не готов к переезду"
                ),
                callback_data=f"settings:relocation:{user_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text=(
                    "🟢 Автоотклики включены"
                    if settings.auto_apply_enabled
                    else "⚪ Автоотклики выключены"
                ),
                callback_data=f"settings:auto_apply:{user_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text="🔄 Обновить настройки",
                callback_data=f"settings:refresh:{user_id}",
            )
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def create_options_keyboard(
    options: dict,
    selected: list,
    prefix: str,
    user_id: int,
) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(
                text=f"{'✅' if code in selected else '⬜'} {title}",
                callback_data=f"{prefix}:{user_id}:{code.value}",
            )
        ]
        for code, title in options.items()
    ]
    rows.append(
        [
            InlineKeyboardButton(
                text="↩️ Назад к настройкам",
                callback_data=f"settings:refresh:{user_id}",
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def format_settings(settings: ProfileSettings) -> str:
    specializations = (
        ", ".join(SPECIALIZATIONS[item] for item in settings.specializations)
        or "Не выбраны"
    )
    schedules = (
        ", ".join(SCHEDULES[item] for item in settings.preferred_schedules)
        or "Любой график"
    )
    city = html.escape(settings.city) if settings.city else "Не указан"
    return (
        "⚙️ <b>Настройки профиля</b>\n\n"
        f"Направления: {specializations}\n"
        f"Город: {city}\n"
        f"Готовность к переезду: "
        f"{'Да' if settings.willing_to_relocate else 'Нет'}\n"
        f"График: {schedules}\n"
        f"Автоотклики: "
        f"{'Включены' if settings.auto_apply_enabled else 'Выключены'}\n\n"
        f"<i>Версия настроек: {settings.settings_revision}</i>\n\n"
        "Выбери параметр для изменения."
    )


async def owned_settings(
    profile_service: ProfileService,
    user_id: int,
    telegram_id: int,
) -> ProfileSettings:
    settings = await profile_service.get_profile(user_id)
    if settings.telegram_user_id != telegram_id:
        raise PermissionError("The profile does not belong to this Telegram user")
    return settings


async def settings_for_telegram_user(
    profile_service: ProfileService,
    telegram_id: int,
) -> ProfileSettings:
    user_id = await profile_service.get_user_id(telegram_id)
    if user_id is None:
        return await profile_service.register_user(telegram_id)
    return await owned_settings(profile_service, user_id, telegram_id)


async def edit_message(
    callback: CallbackQuery,
    text: str,
    keyboard: InlineKeyboardMarkup,
) -> None:
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(
                text,
                reply_markup=keyboard,
                parse_mode="HTML",
            )
        except TelegramBadRequest as error:
            if "message is not modified" not in error.message:
                raise
