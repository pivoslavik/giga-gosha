import asyncio
from datetime import datetime, time, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

from aiogram.types import CallbackQuery, Chat, Message, Update, User

from services.bot import runtime
from services.bot.backend.applications.models import AutoApplicationsPage
from services.bot.config import BotConfig
from services.bot.handlers.notifications import NotificationSettingsStates
from services.bot.handlers.settings.common import SettingsStates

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


def test_runtime_starts_and_routes_menu_before_free_text(monkeypatch):
    pool = AsyncMock()
    monkeypatch.setattr(runtime, "DatabaseConfig", lambda: None)
    monkeypatch.setattr(runtime, "add_new_connection", AsyncMock(return_value=pool))
    monkeypatch.setattr(runtime.web.TCPSite, "start", AsyncMock())
    monkeypatch.setattr(runtime.Notifications, "run", AsyncMock())
    monkeypatch.setattr(
        runtime.ProfileService, "get_user_id", AsyncMock(return_value=1)
    )
    monkeypatch.setattr(
        runtime.ResumeService, "list_for_user", AsyncMock(return_value=[])
    )
    monkeypatch.setattr(
        runtime.NotificationsRepository,
        "get_settings",
        AsyncMock(return_value=(time(9), time(19))),
    )
    answer = AsyncMock()
    monkeypatch.setattr(Message, "answer", answer)
    history = AsyncMock(
        return_value=AutoApplicationsPage(
            items=[], has_more=False, offset=0, page_size=10
        )
    )
    monkeypatch.setattr(runtime.AutoApplicationsService, "list_confirmed_auto", history)
    edit = AsyncMock()
    callback_answer = AsyncMock()
    monkeypatch.setattr(Message, "edit_text", edit)
    monkeypatch.setattr(CallbackQuery, "answer", callback_answer)
    act = AsyncMock(return_value="Ответ сохранён")
    monkeypatch.setattr(runtime.ApplicationDispatchService, "act", act)
    monkeypatch.setattr(runtime.ApplicationDispatchService, "run", AsyncMock())
    polling = AsyncMock()

    async def start_polling(dispatcher, bot, **kwargs):
        await polling()
        state = dispatcher.fsm.get_context(
            bot=bot, chat_id=TELEGRAM_ID, user_id=TELEGRAM_ID
        )
        await state.set_state(SettingsStates.waiting_for_city)
        await state.update_data(user_id=1)
        await dispatcher.feed_update(bot, make_update("Уведомления", 1))
        assert "Настройки уведомлений" in answer.await_args.args[0]
        assert await state.get_state() is None
        assert await state.get_data() == {}

        await state.set_state(NotificationSettingsStates.waiting_for_start)
        await dispatcher.feed_update(bot, make_update("   ", 2))
        assert "Неверный формат" in answer.await_args.args[0]
        assert (
            await state.get_state()
            == NotificationSettingsStates.waiting_for_start.state
        )
        await dispatcher.feed_update(bot, make_update("Мои резюме", 3))
        assert "Мои резюме" in answer.await_args.args[0]
        assert await state.get_state() is None

        for update_id, text in enumerate(["Автоотклики", "/auto_applications"], 4):
            await state.set_state(SettingsStates.waiting_for_city)
            await dispatcher.feed_update(bot, make_update(text, update_id))
            assert await state.get_state() is None
            history.assert_awaited_with(TELEGRAM_ID, offset=0, page_size=10)
            assert answer.await_args.args[0] == "Подтверждённых автооткликов пока нет"

        message = make_update("История", 6).message
        callback = CallbackQuery(
            id="page",
            chat_instance="chat",
            from_user=message.from_user,
            message=message.model_copy(
                update={"from_user": User(id=bot.id, is_bot=True, first_name="Bot")}
            ),
            data="auto_applications:page:10",
        )
        await dispatcher.feed_update(bot, Update(update_id=6, callback_query=callback))
        history.assert_awaited_with(TELEGRAM_ID, offset=10, page_size=10)
        edit.assert_awaited_once()
        callback_answer.assert_awaited_once()

        invalid = callback.model_copy(
            update={"data": "auto_applications:page:99999999999999999990"}
        )
        await dispatcher.feed_update(bot, Update(update_id=7, callback_query=invalid))
        assert history.await_count == 3
        callback_answer.assert_awaited_with("Некорректная страница.", show_alert=True)

        await state.set_state(SettingsStates.waiting_for_city)
        event_id = uuid4()
        await dispatcher.feed_update(
            bot,
            Update(
                update_id=8,
                callback_query=callback.model_copy(
                    update={"data": f"app:act:{event_id}"}
                ),
            ),
        )
        act.assert_awaited_once_with(TELEGRAM_ID, event_id=event_id)
        assert await state.get_state() is None
        prompt = callback.message.model_copy(update={"text": "Вопрос 1 из 1"})
        reply = make_update("Завтра", 9).message.model_copy(
            update={"reply_to_message": prompt}
        )
        await dispatcher.feed_update(bot, Update(update_id=9, message=reply))
        act.assert_awaited_with(TELEGRAM_ID, message_id=6, answer="Завтра")

    monkeypatch.setattr(runtime.Dispatcher, "start_polling", start_polling)
    asyncio.run(
        runtime.run(
            BotConfig(
                token="123456:fake",
                kafka_notifications_enabled=False,
                applications_enabled=True,
            )
        )
    )
    polling.assert_awaited_once()
    pool.close.assert_awaited_once()
