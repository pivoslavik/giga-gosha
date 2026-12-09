from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from packages.applications.models import ApplicationAction


def present_action(
    action: ApplicationAction,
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
