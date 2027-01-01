import asyncio
from types import SimpleNamespace

from services.bot.middleware import NavigationStateMiddleware


class FakeState:
    def __init__(self):
        self.cleared = False

    async def clear(self):
        self.cleared = True


def test_message_navigation_clears_fsm_before_handler():
    async def run():
        state = FakeState()
        event = SimpleNamespace(text="Уведомления")

        async def handler(_, data):
            assert data["state"].cleared
            return "routed"

        result = await NavigationStateMiddleware()(handler, event, {"state": state})
        assert result == "routed"

    asyncio.run(run())


def test_menu_command_clears_fsm_before_handler():
    async def run():
        state = FakeState()
        event = SimpleNamespace(text="/resumes")

        async def handler(_, data):
            assert data["state"].cleared

        await NavigationStateMiddleware()(handler, event, {"state": state})

    asyncio.run(run())


def test_notification_callback_clears_fsm_before_handler():
    async def run():
        state = FakeState()
        event = SimpleNamespace(data="notification_settings:start", message=None)

        async def handler(_, data):
            assert data["state"].cleared

        await NavigationStateMiddleware()(handler, event, {"state": state})

    asyncio.run(run())


def test_regular_text_does_not_clear_fsm():
    async def run():
        state = FakeState()
        event = SimpleNamespace(text="Санкт-Петербург")

        async def handler(_, data):
            assert not data["state"].cleared

        await NavigationStateMiddleware()(handler, event, {"state": state})

    asyncio.run(run())
