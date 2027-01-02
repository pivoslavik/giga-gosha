from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup

from services.bot.backend.profile.service import ProfileService


def setup_start_handler(profile_service: ProfileService) -> Router:
    router = Router()

    @router.message(CommandStart())
    async def start_handler(message: Message) -> None:
        settings = await profile_service.register_user(message.from_user.id)
        keyboard = ReplyKeyboardMarkup(
            keyboard=[
                [KeyboardButton(text="Подключить аккаунт")],
                [KeyboardButton(text="Мои резюме")],
                [KeyboardButton(text="Автоотклики")],
                [KeyboardButton(text="Уведомления")],
            ],
            resize_keyboard=True,
        )
        await message.answer(
            "Привет! Я Giga Gosha — бот для подбора вакансий.\n\n"
            "Я помогу настроить поиск вакансий по твоему профилю.\n\n"
            "Для настройки используй команду /settings.\n"
            "Чтобы войти на hh.ru или Хабр Карьеру, нажми «Подключить аккаунт» или введи /menu.\n"
            "Для управления резюме нажми «Мои резюме».\n"
            "Для просмотра подтверждённых автооткликов нажми «Автоотклики».\n"
            "Для настройки времени уведомлений нажми «Уведомления».\n\n"
            f"ID профиля: {settings.user_id}",
            reply_markup=keyboard,
        )

    return router
