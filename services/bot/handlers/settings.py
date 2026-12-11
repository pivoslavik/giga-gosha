import html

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
from pydantic import ValidationError

from packages.contracts.profile import (
    SCHEDULES,
    SPECIALIZATIONS,
    Schedule,
    Specialization,
)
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


def setup_settings_handler(profile_service: ProfileService) -> Router:
    router = Router()

    async def owned_settings(user_id: int, telegram_id: int) -> ProfileSettings:
        settings = await profile_service.get_profile(user_id)
        if settings.telegram_user_id != telegram_id:
            raise PermissionError("The profile does not belong to this Telegram user")
        return settings

    async def settings_for_telegram_user(telegram_id: int) -> ProfileSettings:
        user_id = await profile_service.get_user_id(telegram_id)
        if user_id is None:
            return await profile_service.register_user(telegram_id)
        return await owned_settings(user_id, telegram_id)

    async def edit_message(
        callback: CallbackQuery,
        text: str,
        keyboard: InlineKeyboardMarkup,
    ) -> None:
        if isinstance(callback.message, Message):
            await callback.message.edit_text(
                text,
                reply_markup=keyboard,
                parse_mode="HTML",
            )

    @router.message(Command("settings"))
    async def show_settings(message: Message) -> None:
        settings = await settings_for_telegram_user(message.from_user.id)
        await message.answer(
            format_settings(settings),
            reply_markup=create_settings_keyboard(settings),
            parse_mode="HTML",
        )

    @router.callback_query(F.data.startswith("settings:refresh:"))
    async def refresh_settings(callback: CallbackQuery) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        settings = await owned_settings(user_id, callback.from_user.id)
        await edit_message(
            callback,
            format_settings(settings),
            create_settings_keyboard(settings),
        )
        await callback.answer()

    @router.callback_query(F.data.startswith("settings:specializations:"))
    async def show_specializations(callback: CallbackQuery) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        settings = await owned_settings(user_id, callback.from_user.id)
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

    @router.callback_query(F.data.startswith("spec:"))
    async def toggle_specialization(callback: CallbackQuery) -> None:
        _, raw_user_id, raw_code = callback.data.split(":", 2)
        try:
            specialization = Specialization(raw_code)
        except ValueError:
            await callback.answer("Unknown specialization", show_alert=True)
            return

        user_id = int(raw_user_id)
        settings = await owned_settings(user_id, callback.from_user.id)
        if specialization in settings.specializations:
            remaining = [
                item for item in settings.specializations if item != specialization
            ]
            if not remaining:
                settings.auto_apply_enabled = False
            settings.specializations = remaining
        else:
            settings.specializations = settings.specializations + [specialization]

        settings = await profile_service.update_profile(settings)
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
        await callback.answer("Выбор сохранён")

    @router.callback_query(F.data.startswith("settings:schedules:"))
    async def show_schedules(callback: CallbackQuery) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        settings = await owned_settings(user_id, callback.from_user.id)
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

    @router.callback_query(F.data.startswith("schedule:"))
    async def toggle_schedule(callback: CallbackQuery) -> None:
        _, raw_user_id, raw_code = callback.data.split(":", 2)
        try:
            schedule = Schedule(raw_code)
        except ValueError:
            await callback.answer("Unknown schedule", show_alert=True)
            return

        user_id = int(raw_user_id)
        settings = await owned_settings(user_id, callback.from_user.id)
        if schedule in settings.preferred_schedules:
            settings.preferred_schedules = [
                item for item in settings.preferred_schedules if item != schedule
            ]
        else:
            settings.preferred_schedules = settings.preferred_schedules + [schedule]

        settings = await profile_service.update_profile(settings)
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
        await callback.answer("График сохранён")

    @router.callback_query(F.data.startswith("settings:city:cancel:"))
    async def cancel_city_callback(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        await state.clear()
        settings = await owned_settings(user_id, callback.from_user.id)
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
        await owned_settings(user_id, callback.from_user.id)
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
        settings = await owned_settings(user_id, message.from_user.id)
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
        settings = await owned_settings(data["user_id"], message.from_user.id)
        settings.city = city
        settings = await profile_service.update_profile(settings)
        await state.clear()
        await message.answer(
            format_settings(settings),
            reply_markup=create_settings_keyboard(settings),
            parse_mode="HTML",
        )

    @router.callback_query(F.data.startswith("settings:relocation:"))
    async def toggle_relocation(callback: CallbackQuery) -> None:
        user_id = int(callback.data.rsplit(":", 1)[1])
        settings = await owned_settings(user_id, callback.from_user.id)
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
        settings = await owned_settings(user_id, callback.from_user.id)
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
