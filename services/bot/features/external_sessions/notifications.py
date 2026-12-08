import asyncio

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)
from aiogram.types import LinkPreviewOptions
from .client import IntegrationUnavailable
from .presentation import present


class Notifications:
    def __init__(self, bot, client):
        self.bot = bot
        self.client = client

    async def run(self):
        while True:
            try:
                for job in await self.client.notifications():
                    text, markup = present(job)
                    try:
                        await self.bot.edit_message_text(
                            text,
                            chat_id=job["telegram_id"],
                            message_id=job["message_id"],
                            reply_markup=markup,
                            link_preview_options=LinkPreviewOptions(is_disabled=True),
                        )
                    except TelegramRetryAfter as error:
                        await asyncio.sleep(error.retry_after)
                        continue
                    except TelegramForbiddenError:
                        await self.client.cancel(job["telegram_id"], job["id"])
                    except TelegramBadRequest as error:
                        if "message is not modified" not in error.message.lower():
                            await self.client.cancel(job["telegram_id"], job["id"])
                    except TelegramNetworkError:
                        continue
                    await self.client.acknowledge(job["id"], job["revision"])
            except IntegrationUnavailable:
                pass
            await asyncio.sleep(2)
