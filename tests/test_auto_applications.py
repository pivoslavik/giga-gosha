import asyncio
from datetime import datetime, timezone
from uuid import uuid4

from packages.platforms import PlatformSource
from services.bot.backend.applications.models import (
    AutoApplicationSummary,
    AutoApplicationsPage,
)
from services.bot.backend.applications.repository import AutoApplicationsRepository
from services.bot.features.applications.auto_applications import (
    present_auto_applications,
)


def make_application(**changes):
    values = {
        "application_id": uuid4(),
        "title": "Стажёр Go backend",
        "source": PlatformSource.HH,
        "url": "https://hh.ru/vacancy/12345",
        "sent_at": datetime(2026, 12, 20, 10, 13, tzinfo=timezone.utc),
    }
    values.update(changes)
    return AutoApplicationSummary(**values)


def test_empty_history_uses_issue_message():
    page = AutoApplicationsPage(items=[], has_more=False, offset=0, page_size=10)

    text, keyboard = present_auto_applications(page)

    assert text == "Подтверждённых автооткликов пока нет"
    assert keyboard is None


def test_history_shows_platform_title_moscow_time_and_direct_link():
    item = make_application(title="<Backend & Go>")
    page = AutoApplicationsPage(items=[item], has_more=False, offset=0, page_size=10)

    text, keyboard = present_auto_applications(page)

    assert "&lt;Backend &amp; Go&gt;" in text
    assert "Площадка: hh.ru" in text
    assert "20.12.2026 13:13 МСК" in text
    assert keyboard.inline_keyboard[0][0].url == "https://hh.ru/vacancy/12345"


def test_history_formats_habr_source_and_pagination():
    page = AutoApplicationsPage(
        items=[make_application(source=PlatformSource.HABR, url="https://career.habr.com/vacancies/123")],
        has_more=True,
        offset=10,
        page_size=10,
    )

    text, keyboard = present_auto_applications(page)

    assert "Площадка: Хабр Карьера" in text
    assert keyboard.inline_keyboard[-1][0].callback_data == "auto_applications:page:0"
    assert keyboard.inline_keyboard[-1][1].callback_data == "auto_applications:page:20"


def test_repository_filters_confirmed_auto_and_sorts_newest_first():
    class FakeConnection:
        def __init__(self):
            self.query = ""
            self.args = None

        async def fetch(self, query, *args):
            self.query = query
            self.args = args
            return [
                {
                    "application_id": uuid4(),
                    "title": "Backend",
                    "source": "hh",
                    "url": "https://hh.ru/vacancy/123",
                    "sent_at": datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc),
                }
            ]

    class Acquire:
        def __init__(self, connection):
            self.connection = connection

        async def __aenter__(self):
            return self.connection

        async def __aexit__(self, *_):
            return None

    class FakePool:
        def __init__(self, connection):
            self.connection = connection

        def acquire(self):
            return Acquire(self.connection)

    async def run():
        connection = FakeConnection()
        repository = AutoApplicationsRepository(FakePool(connection))
        page = await repository.list_confirmed_auto(777, offset=20, page_size=10)

        assert connection.args == (777, 11, 20)
        assert "a.status = 'sent'" in connection.query
        assert "a.mode = 'auto'" in connection.query
        assert "a.sent_at IS NOT NULL" in connection.query
        assert "ORDER BY a.sent_at DESC, a.application_id DESC" in connection.query
        assert len(page.items) == 1
        assert page.items[0].title == "Backend"

    asyncio.run(run())


def test_router_factory_registers_message_and_page_handlers():
    from services.bot.handlers.auto_applications import setup_auto_applications_handler

    router = setup_auto_applications_handler(None)

    assert router.name == "auto_applications"
    assert router.message.handlers
    assert router.callback_query.handlers
