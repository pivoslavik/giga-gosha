
from aiogram import Router, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from services.bot.backend.profile.service import ProfileService
from services.bot.backend.profile.models import ProfileSettings
from packages.contracts.profile import (
    SPECIALIZATIONS,
    SCHEDULES,
)


class SettingsStates(StatesGroup):
    waiting_for_city = State()


def create_settings_keyboard(
    settings: ProfileSettings,
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="💻 Направления",
                    callback_data="settings:specializations",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🕒 График работы",
                    callback_data="settings:schedules",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🏙 Изменить город",
                    callback_data="settings:city",
                )
            ],
            [
                InlineKeyboardButton(
                    text=(
                        "✅ Готов к переезду"
                        if settings.willing_to_relocate
                        else "❌ Не готов к переезду"
                    ),
                    callback_data="settings:relocation",
                )
            ],
            [
                InlineKeyboardButton(
                    text=(
                        "🟢 Автоотклики включены"
                        if settings.auto_apply_enabled
                        else "⚪ Автоотклики выключены"
                    ),
                    callback_data="settings:auto_apply",
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔄 Обновить настройки",
                    callback_data="settings:refresh",
                )
            ],
        ]
    )


def create_options_keyboard(
    options: dict[str, str],
    selected: list[str],
    prefix: str,
) -> InlineKeyboardMarkup:
    buttons = []

    for code, title in options.items():
        mark = "✅" if code in selected else "⬜"

        buttons.append([
            InlineKeyboardButton(
                text=f"{mark} {title}",
                callback_data=f"{prefix}:toggle:{code}",
            )
        ])

    buttons.append([
        InlineKeyboardButton(
            text="↩️ Назад к настройкам",
            callback_data="settings:refresh",
        )
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


def format_settings(settings: ProfileSettings) -> str:
    specializations = (
        ", ".join(
            SPECIALIZATIONS[code]
            for code in settings.specializations
            if code in SPECIALIZATIONS
        )
        if settings.specializations
        else "Не выбраны"
    )

    schedules = (
        ", ".join(
            SCHEDULES[code]
            for code in settings.preferred_schedules
            if code in SCHEDULES
        )
        if settings.preferred_schedules
        else "Любой график"
    )

    return (
        "⚙️ <b>Настройки профиля</b>\n\n"
        f"Направления: {specializations}\n"
        f"Город: {settings.city or 'Не указан'}\n"
        f"Готовность к переезду: "
        f"{'Да' if settings.willing_to_relocate else 'Нет'}\n"
        f"График: {schedules}\n"
        f"Автоотклики: "
        f"{'Включены' if settings.auto_apply_enabled else 'Выключены'}\n\n"
        f"<i>Версия настроек: {settings.settings_revision}</i>\n\n"
        "Выбери параметр для изменения."
    )


def setup_settings_handler(
    profile_service: ProfileService,
) -> Router:
    router = Router()

    async def get_user_settings(
        telegram_user_id: int,
    ) -> ProfileSettings:
        settings = await profile_service.get_settings(
            telegram_user_id
        )

        if settings is None:
            settings = await profile_service.register_user(
                telegram_user_id
            )

        return settings

    async def show_main_menu(message: Message) -> None:
        settings = await get_user_settings(message.from_user.id)

        await message.answer(
            format_settings(settings),
            reply_markup=create_settings_keyboard(settings),
            parse_mode="HTML",
        )

    async def update_message(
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
    async def settings_handler(message: Message) -> None:
        await show_main_menu(message)

    @router.callback_query(F.data == "settings:refresh")
    async def refresh_settings(callback: CallbackQuery) -> None:
        settings = await get_user_settings(callback.from_user.id)

        await update_message(
            callback,
            format_settings(settings),
            create_settings_keyboard(settings),
        )

        await callback.answer()

    @router.callback_query(F.data == "settings:specializations")
    async def show_specializations(
        callback: CallbackQuery,
    ) -> None:
        settings = await get_user_settings(callback.from_user.id)

        await update_message(
            callback,
            "💻 <b>Выбери направления поиска</b>\n\n"
            "Можно выбрать несколько вариантов.",
            create_options_keyboard(
                SPECIALIZATIONS,
                settings.specializations,
                "spec",
            ),
        )

        await callback.answer()

    @router.callback_query(F.data.startswith("spec:toggle:"))
    async def toggle_specialization(
        callback: CallbackQuery,
    ) -> None:
        code = callback.data.split(":")[-1]

        if code not in SPECIALIZATIONS:
            await callback.answer(
                "Неизвестное направление",
                show_alert=True,
            )
            return

        def change(settings: ProfileSettings) -> None:
            if code in settings.specializations:
                settings.specializations.remove(code)
            else:
                settings.specializations.append(code)

        settings = await profile_service.mutate_settings(
            callback.from_user.id,
            change,
        )

        await update_message(
            callback,
            "💻 <b>Выбери направления поиска</b>\n\n"
            "Можно выбрать несколько вариантов.",
            create_options_keyboard(
                SPECIALIZATIONS,
                settings.specializations,
                "spec",
            ),
        )

        await callback.answer("Выбор сохранён")

    @router.callback_query(F.data == "settings:schedules")
    async def show_schedules(
        callback: CallbackQuery,
    ) -> None:
        settings = await get_user_settings(callback.from_user.id)

        await update_message(
            callback,
            "🕒 <b>Выбери предпочтительный график</b>\n\n"
            "Если ничего не выбрано, подходят вакансии с любым графиком.",
            create_options_keyboard(
                SCHEDULES,
                settings.preferred_schedules,
                "schedule",
            ),
        )

        await callback.answer()

    @router.callback_query(F.data.startswith("schedule:toggle:"))
    async def toggle_schedule(
        callback: CallbackQuery,
    ) -> None:
        code = callback.data.split(":")[-1]

        if code not in SCHEDULES:
            await callback.answer(
                "Неизвестный график",
                show_alert=True,
            )
            return

        def change(settings: ProfileSettings) -> None:
            if code in settings.preferred_schedules:
                settings.preferred_schedules.remove(code)
            else:
                settings.preferred_schedules.append(code)

        settings = await profile_service.mutate_settings(
            callback.from_user.id,
            change,
        )

        await update_message(
            callback,
            "🕒 <b>Выбери предпочтительный график</b>\n\n"
            "Если ничего не выбрано, подходят вакансии с любым графиком.",
            create_options_keyboard(
                SCHEDULES,
                settings.preferred_schedules,
                "schedule",
            ),
        )

        await callback.answer("График сохранён")

    @router.callback_query(F.data == "settings:city")
    async def edit_city(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        await state.set_state(SettingsStates.waiting_for_city)

        cancel_keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="❌ Отменить ввод",
                        callback_data="settings:city:cancel",
                    )
                ]
            ]
        )

        if isinstance(callback.message, Message):
            await callback.message.answer(
                "🏙 Напиши название города:",
                reply_markup=cancel_keyboard,
            )

        await callback.answer()

    @router.callback_query(F.data == "settings:city:cancel")
    async def cancel_city_input_callback(
        callback: CallbackQuery,
        state: FSMContext,
    ) -> None:
        await state.clear()

        settings = await get_user_settings(callback.from_user.id)

        if isinstance(callback.message, Message):
            await callback.message.edit_text(
                "❌ Ввод города отменён.\n\n"
                + format_settings(settings),
                reply_markup=create_settings_keyboard(settings),
                parse_mode="HTML",
            )

        await callback.answer("Ввод отменён")

    @router.message(
        SettingsStates.waiting_for_city,
        Command("cancel"),
    )
    async def cancel_city_input_message(
        message: Message,
        state: FSMContext,
    ) -> None:
        await state.clear()

        settings = await get_user_settings(message.from_user.id)

        await message.answer(
            "❌ Ввод города отменён.\n\n"
            + format_settings(settings),
            reply_markup=create_settings_keyboard(settings),
            parse_mode="HTML",
        )

    @router.message(SettingsStates.waiting_for_city)
    async def save_city(
        message: Message,
        state: FSMContext,
    ) -> None:
        city = (message.text or "").strip()

        if not city:
            await message.answer(
                "Название города не должно быть пустым."
            )
            return

        settings = await profile_service.mutate_settings(
            message.from_user.id,
            lambda current: setattr(current, "city", city),
        )

        await state.clear()

        await message.answer(
            format_settings(settings),
            reply_markup=create_settings_keyboard(settings),
            parse_mode="HTML",
        )

    @router.callback_query(F.data == "settings:relocation")
    async def toggle_relocation(
        callback: CallbackQuery,
    ) -> None:
        settings = await profile_service.mutate_settings(
            callback.from_user.id,
            lambda current: setattr(
                current,
                "willing_to_relocate",
                not current.willing_to_relocate,
            ),
        )

        await update_message(
            callback,
            format_settings(settings),
            create_settings_keyboard(settings),
        )

        await callback.answer("Настройки переезда сохранены")

    @router.callback_query(F.data == "settings:auto_apply")
    async def toggle_auto_apply(
        callback: CallbackQuery,
    ) -> None:
        try:
            settings = await profile_service.mutate_settings(
                callback.from_user.id,
                lambda current: setattr(
                    current,
                    "auto_apply_enabled",
                    not current.auto_apply_enabled,
                ),
            )
        except ValueError as error:
            await callback.answer(
                str(error),
                show_alert=True,
            )
            return

        await update_message(
            callback,
            format_settings(settings),
            create_settings_keyboard(settings),
        )

        await callback.answer("Настройки автооткликов сохранены")

    return router
