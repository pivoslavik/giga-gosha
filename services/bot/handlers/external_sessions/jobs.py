from uuid import UUID

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message
from packages.platforms import PlatformSource
from ...features.external_sessions.client import (
    IntegrationClient,
    IntegrationUnavailable,
)
from ...features.external_sessions.presentation import platform_menu
from ...features.external_sessions.service import enqueue

router = Router(name="browser_jobs")


@router.callback_query(F.data == "external_session:menu")
async def show_menu(callback: CallbackQuery):
    await callback.answer()
    if (
        isinstance(callback.message, Message)
        and callback.message.chat.type == "private"
    ):
        await callback.message.answer(
            "Выберите площадку:", reply_markup=platform_menu()
        )


@router.callback_query(
    F.data.regexp(r"^external_session:(restore|check_auth|delete):(hh|habr)$")
)
async def operation(callback: CallbackQuery, integration_client: IntegrationClient):
    _, kind, source = callback.data.split(":")
    await enqueue(callback, PlatformSource(source), integration_client, kind)


@router.callback_query(F.data.startswith("browser_job:cancel:"))
async def cancel(callback: CallbackQuery, integration_client: IntegrationClient):
    await callback.answer()
    try:
        job_id = UUID(callback.data.split(":", 2)[2])
        await integration_client.cancel(callback.from_user.id, job_id)
    except (ValueError, IntegrationUnavailable):
        if isinstance(callback.message, Message):
            await callback.message.answer(
                "Не удалось подтвердить отмену. Попробуйте ещё раз."
            )


@router.callback_query(F.data.startswith("browser_job:save:"))
async def save(callback: CallbackQuery, integration_client: IntegrationClient):
    if (
        not isinstance(callback.message, Message)
        or callback.message.chat.type != "private"
    ):
        await callback.answer("Откройте бота в личном чате", show_alert=True)
        return
    await callback.answer("Сохраняю сессию…")
    try:
        job_id = UUID(callback.data.split(":", 2)[2])
        await integration_client.save(callback.from_user.id, job_id)
    except (ValueError, IntegrationUnavailable):
        await callback.message.answer(
            "Не удалось подтвердить сохранение. Проверьте статус сессии и попробуйте ещё раз."
        )
