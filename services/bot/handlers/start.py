
from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from services.bot.backend.profile.service import ProfileService


def setup_start_handler(
    profile_service: ProfileService,
) -> Router:
    router = Router()

    @router.message(CommandStart())
    async def start_handler(message: Message) -> None:
        settings = await profile_service.register_user(
            telegram_user_id=message.from_user.id
        )

        await message.answer(
            "Привет! Я Giga Gosha — бот для подбора вакансий.\n\n"
            "Я помогу настроить поиск вакансий по твоему профилю.\n\n"
            "Для настройки используй команду /settings.\n\n"
            f"ID профиля: {settings.user_id}"
        )

    return router
