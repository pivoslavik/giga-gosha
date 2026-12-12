from aiogram import F, Router

from packages.contracts.profile import (
    SCHEDULES,
    SPECIALIZATIONS,
    Schedule,
    Specialization,
)
from services.bot.backend.profile.service import ProfileService
from services.bot.handlers.settings.common import (
    create_options_keyboard,
    edit_message,
    owned_settings,
)


def create_selections_router(profile_service: ProfileService) -> Router:
    router = Router()

    @router.callback_query(F.data.startswith("spec:"))
    async def toggle_specialization(callback) -> None:
        _, raw_user_id, raw_code = callback.data.split(":", 2)
        try:
            specialization = Specialization(raw_code)
        except ValueError:
            await callback.answer("Unknown specialization", show_alert=True)
            return

        user_id = int(raw_user_id)
        settings = await owned_settings(
            profile_service,
            user_id,
            callback.from_user.id,
        )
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

    @router.callback_query(F.data.startswith("schedule:"))
    async def toggle_schedule(callback) -> None:
        _, raw_user_id, raw_code = callback.data.split(":", 2)
        try:
            schedule = Schedule(raw_code)
        except ValueError:
            await callback.answer("Unknown schedule", show_alert=True)
            return

        user_id = int(raw_user_id)
        settings = await owned_settings(
            profile_service,
            user_id,
            callback.from_user.id,
        )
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

    return router
