from aiogram import Router, F
from aiogram.types import CallbackQuery


router = Router(name="external_session_hh")


@router.callback_query(F.data == "external_session:hh")
async def connect_hh(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer("Подключение аккаунта HeadHunter")
