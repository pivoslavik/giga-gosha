from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from packages.applications.models import ApplicationAction
from services.bot.backend.applications.dispatch import RETRY_REASONS
from services.bot.backend.applications.models import DispatchTask
from .auto_applications import PLATFORM_NAMES


def present_action(
    action: ApplicationAction,
    event_id=None,
) -> tuple[list[str], InlineKeyboardMarkup]:
    paragraphs = [action.instructions]
    if action.questions:
        paragraphs.append("\n".join(question.text for question in action.questions))
    if action.cover_letter:
        paragraphs.append(action.cover_letter)
    paragraphs.append(action.vacancy_url)
    text = "\n\n".join(paragraphs)
    # Telegram counts UTF-16 code units; keep supplementary Unicode intact.
    messages = []
    chunk = ""
    units = 0
    for character in text:
        size = 2 if ord(character) > 0xFFFF else 1
        if units + size > 4000:
            messages.append(chunk)
            chunk, units = "", 0
        chunk += character
        units += size
    if chunk:
        messages.append(chunk)
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Открыть вакансию", url=action.vacancy_url)]
        ]
    )
    if event_id is not None:
        if action.reason == "employer_questions_required":
            label = "Ответить на вопросы"
        elif action.reason in RETRY_REASONS:
            label = "Продолжить отклик"
        else:
            label = "Проверить отправку"
        keyboard.inline_keyboard.append(
            [InlineKeyboardButton(text=label, callback_data=f"app:act:{event_id}")]
        )
    return messages, keyboard


async def send_action(bot, telegram_id: int, action: ApplicationAction) -> None:
    """Called by the notifications consumer after resolving the recipient."""
    messages, keyboard = present_action(action)
    for index, text in enumerate(messages):
        await bot.send_message(
            chat_id=telegram_id,
            text=text,
            parse_mode=None,
            reply_markup=keyboard if index == len(messages) - 1 else None,
        )


async def send_offer(bot, task: DispatchTask):
    text = [
        task.title[:512],
        PLATFORM_NAMES[task.source],
        f"Резюме — {task.resume_title[:256]}",
    ]
    if task.score is not None:
        text.append(f"Релевантность — {task.score:.0%}")
    keyboard = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Открыть вакансию", url=task.url)],
            [
                InlineKeyboardButton(
                    text="Откликнуться", callback_data=f"app:apply:{task.dispatch_id}"
                ),
                InlineKeyboardButton(
                    text="Пропустить", callback_data=f"app:skip:{task.dispatch_id}"
                ),
            ],
        ]
    )
    await bot.send_message(
        task.telegram_id,
        "\n".join(text),
        reply_markup=keyboard,
        parse_mode=None,
        request_timeout=20,
    )
