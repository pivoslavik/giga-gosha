from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message
from ...features.external_sessions.presentation import platform_menu

router = Router(name="external_sessions_menu")


@router.message(F.text == "Подключить аккаунт")
@router.message(Command("menu"))
async def external_session_menu(message: Message):
    if message.chat.type != "private":
        await message.answer("Откройте бота в личном чате.")
        return
    await message.answer(
        "Выберите площадку и нажмите «Войти». Откройте ссылку на компьютере "
        "с Docker, войдите в аккаунт и нажмите «Сохранить и завершить».\n\n"
        "Для отклика на hh.ru используется резюме по умолчанию, "
        "на Хабр Карьере — ваш профиль.",
        reply_markup=platform_menu(),
    )
