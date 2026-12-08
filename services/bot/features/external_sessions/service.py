from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.types import CallbackQuery, Message, LinkPreviewOptions
from packages.platforms import PlatformSource
from .client import IntegrationClient, IntegrationUnavailable, JobConflict
from .presentation import present


async def enqueue(
    callback: CallbackQuery,
    source: PlatformSource,
    client: IntegrationClient,
    kind="login",
):
    if (
        not isinstance(callback.message, Message)
        or callback.message.chat.type != "private"
    ):
        await callback.answer("Откройте бота в личном чате", show_alert=True)
        return
    await callback.answer()
    try:
        job = await client.create(
            callback.from_user.id, callback.message.message_id, source, kind
        )
    except (IntegrationUnavailable, JobConflict) as error:
        await callback.message.answer(str(error))
        return
    # Show the current operation immediately, including when a different kind
    # was already active. Notifications keep this same menu up to date.
    text, markup = present(job)
    try:
        await callback.message.edit_text(
            text,
            reply_markup=markup,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    except (TelegramBadRequest, TelegramNetworkError):
        # The queued notification retries delivery if the immediate edit fails.
        pass
