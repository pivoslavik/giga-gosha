import asyncio
from datetime import datetime, timezone

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.storage.memory import MemoryStorage, SimpleEventIsolation
from aiogram.types import Chat, Message, Update, User

from services.bot.handlers.notifications import NotificationSettingsStates
from services.bot.handlers.settings.common import SettingsStates
from services.bot.middleware import NavigationStateMiddleware

TELEGRAM_ID = 777


def make_update(text: str, update_id: int) -> Update:
    return Update(
        update_id=update_id,
        message=Message(
            message_id=update_id,
            date=datetime.now(timezone.utc),
            chat=Chat(id=TELEGRAM_ID, type="private"),
            from_user=User(id=TELEGRAM_ID, is_bot=False, first_name="Test"),
            text=text,
        ),
    )


def create_dispatcher_and_routes(calls: list[str]):
    dispatcher = Dispatcher(
        storage=MemoryStorage(),
        events_isolation=SimpleEventIsolation(),
    )
    dispatcher.update.outer_middleware(NavigationStateMiddleware(dispatcher.fsm))

    # Match the runtime ordering: free-text settings handlers are registered
    # before the menu/navigation handlers.
    settings_router = Router(name="settings_input")

    @settings_router.message(StateFilter(SettingsStates.waiting_for_city), F.text)
    async def receive_city(message: Message):
        calls.append("city_input")

    notifications_router = Router(name="notifications_menu")

    @notifications_router.message(F.text == "Уведомления")
    async def open_notifications(message: Message):
        calls.append("notifications_menu")

    resumes_router = Router(name="resumes_menu")

    @resumes_router.message(F.text == "Мои резюме")
    async def open_resumes(message: Message):
        calls.append("resumes_menu")

    notification_time_router = Router(name="notification_time_input")

    @notification_time_router.message(
        StateFilter(NotificationSettingsStates.waiting_for_start),
        F.text,
    )
    async def receive_notification_time(message: Message):
        calls.append("notification_time_input")

    dispatcher.include_router(settings_router)
    dispatcher.include_router(notification_time_router)
    dispatcher.include_router(notifications_router)
    dispatcher.include_router(resumes_router)
    return dispatcher


def test_dispatcher_routes_notifications_button_before_city_input():
    async def run():
        calls = []
        dispatcher = create_dispatcher_and_routes(calls)
        bot = Bot(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        try:
            state = dispatcher.fsm.get_context(
                bot=bot,
                chat_id=TELEGRAM_ID,
                user_id=TELEGRAM_ID,
            )
            await state.set_state(SettingsStates.waiting_for_city)
            await dispatcher.feed_update(bot, make_update("Уведомления", 1))
            assert calls == ["notifications_menu"]
        finally:
            await dispatcher.storage.close()
            await bot.session.close()

    asyncio.run(run())


def test_dispatcher_routes_resumes_button_before_notification_time_input():
    async def run():
        calls = []
        dispatcher = create_dispatcher_and_routes(calls)
        bot = Bot(token="123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi")
        try:
            state = dispatcher.fsm.get_context(
                bot=bot,
                chat_id=TELEGRAM_ID,
                user_id=TELEGRAM_ID,
            )
            await state.set_state(NotificationSettingsStates.waiting_for_start)
            await dispatcher.feed_update(bot, make_update("Мои резюме", 2))
            assert calls == ["resumes_menu"]
        finally:
            await dispatcher.storage.close()
            await bot.session.close()

    asyncio.run(run())
