from aiogram import F, Router
from aiogram.types import CallbackQuery
from packages.platforms import PlatformSource
from ...features.external_sessions.client import IntegrationClient
from ...features.external_sessions.service import enqueue

router = Router(name="external_session_habr")


@router.callback_query(F.data == "external_session:habr")
async def connect_habr(callback: CallbackQuery, integration_client: IntegrationClient):
    await enqueue(callback, PlatformSource.HABR, integration_client)
