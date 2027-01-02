from uuid import UUID

from aiogram import F, Router
from aiogram.types import CallbackQuery, ForceReply, Message

from services.bot.backend.applications.dispatch import (
    ApplicationDispatchService,
    DispatchRejected,
)
from services.bot.backend.applications.models import QuestionPrompt
from services.bot.features.applications.client import ApplicationsUnavailable


def setup_applications_handler(service: ApplicationDispatchService):
    router = Router(name="application_dispatch")

    async def show(message, telegram_id, result):
        if isinstance(result, QuestionPrompt):
            prompt = await message.answer(
                f"Вопрос {result.number} из {result.total}\n{result.question.text[:1900]}",
                reply_markup=ForceReply(),
                parse_mode=None,
            )
            await service.remember_prompt(telegram_id, prompt.message_id, result)
        else:
            await message.answer(result)

    @router.callback_query(F.data.startswith("app:"), F.message.chat.type == "private")
    async def callback(query: CallbackQuery):
        try:
            _, action, key = query.data.split(":")
            identifier = UUID(key)
        except ValueError:
            await query.answer("Некорректная кнопка")
            return
        await query.answer()
        user = query.from_user.id
        if action in ("apply", "skip"):
            result = await service.decide(user, identifier, action == "apply")
            await query.message.edit_reply_markup(reply_markup=None)
        elif action == "act":
            try:
                result = await service.act(user, event_id=identifier)
            except (DispatchRejected, ApplicationsUnavailable):
                result = "Проверка сейчас недоступна. Попробуйте позже."
        else:
            return
        await show(query.message, user, result)

    @router.message(
        F.chat.type == "private",
        F.reply_to_message.from_user.is_bot,
        F.reply_to_message.text.startswith("Вопрос "),
        F.text,
    )
    async def reply(message: Message):
        result = await service.act(
            message.from_user.id,
            message_id=message.reply_to_message.message_id,
            answer=message.text,
        )
        await show(message, message.from_user.id, result)

    return router
