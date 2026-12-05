from aiogram import Router, F
from aiogram.types import CallbackQuery


router = Router(name="external_session_habr")


@router.callback_query(F.data == "external_session:habr")
async def connect_habr(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer("Подключение аккаунта Хабр Карьеры")
