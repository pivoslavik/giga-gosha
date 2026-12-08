from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message
from ...features.external_sessions.presentation import platform_menu

router = Router(name="external_sessions_menu")


@router.message(F.text == "Подключить аккаунт")
@router.message(Command("start", "menu"))
async def external_session_menu(message: Message):
    if message.chat.type != "private":
        await message.answer("Откройте бота в личном чате.")
        return
    await message.answer("Выберите площадку:", reply_markup=platform_menu())
