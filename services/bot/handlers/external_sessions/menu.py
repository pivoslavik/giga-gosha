from aiogram import Router, F
from aiogram.types import Message
from aiogram.utils import keyboard
from aiogram.utils.keyboard import InlineKeyboardBuilder


router = Router(name="external_sessions_menu")


@router.message(F.text == "Подключить аккаунт")
async def account_menu(message: Message):
    keyboard = InlineKeyboardBuilder()

    keyboard.button(
        text="HeadHunter",
        callback_data="accounts:hh",
    )

    keyboard.button(
        text="Хабр Карьера",
        callback_data="accounts:habr",
    )

    keyboard.adjust(1)

    await message.answer("Выберете площадку:", reply_markup=keyboard.as_markup())
