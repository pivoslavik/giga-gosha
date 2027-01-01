from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from services.bot.backend.applications.service import AutoApplicationsService
from services.bot.features.applications.auto_applications import (
    present_auto_applications,
)

PAGE_SIZE = 10


def setup_auto_applications_handler(
    service: AutoApplicationsService,
) -> Router:
    router = Router(name="auto_applications")

    async def show(
        message: Message,
        *,
        telegram_id: int,
        offset: int = 0,
        edit: bool = False,
    ) -> None:
        if message.chat.type != "private":
            await message.answer("Откройте бота в личном чате.")
            return

        page = await service.list_confirmed_auto(
            telegram_id,
            offset=offset,
            page_size=PAGE_SIZE,
        )
        text, keyboard = present_auto_applications(page)
        if edit:
            await message.edit_text(
                text,
                reply_markup=keyboard,
                parse_mode="HTML",
            )
        else:
            await message.answer(
                text,
                reply_markup=keyboard,
                parse_mode="HTML",
            )

    @router.message(F.text == "Автоотклики")
    @router.message(Command("auto_applications"))
    async def open_auto_applications(message: Message) -> None:
        if message.from_user is not None:
            await show(message, telegram_id=message.from_user.id)

    @router.callback_query(F.data.startswith("auto_applications:page:"))
    async def change_page(callback: CallbackQuery) -> None:
        if not isinstance(callback.message, Message):
            await callback.answer()
            return
        value = callback.data.removeprefix("auto_applications:page:")
        if not value.isascii() or not value.isdecimal():
            await callback.answer("Некорректная страница.", show_alert=True)
            return
        offset = int(value)
        if offset > 2**63 - 1 or offset % PAGE_SIZE:
            await callback.answer("Некорректная страница.", show_alert=True)
            return
        await show(
            callback.message,
            telegram_id=callback.from_user.id,
            offset=offset,
            edit=True,
        )
        await callback.answer()

    return router
