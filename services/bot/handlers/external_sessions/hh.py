from aiogram import F, Router
from aiogram.types import CallbackQuery
from packages.platforms import PlatformSource
from ...features.external_sessions.client import IntegrationClient
from ...features.external_sessions.service import enqueue

router = Router(name="external_session_hh")


@router.callback_query(F.data == "external_session:hh")
async def connect_hh(callback: CallbackQuery, integration_client: IntegrationClient):
    await enqueue(callback, PlatformSource.HH, integration_client)
