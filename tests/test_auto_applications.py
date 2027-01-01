import re
from html import unescape
from datetime import datetime, timezone
from uuid import uuid4

from packages.platforms import PlatformSource
from services.bot.backend.applications.models import (
    AutoApplicationSummary,
    AutoApplicationsPage,
)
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
        items=[
            make_application(
                source=PlatformSource.HABR, url="https://career.habr.com/vacancies/123"
            )
        ],
        has_more=True,
        offset=10,
        page_size=10,
    )

    text, keyboard = present_auto_applications(page)

    assert "Площадка: Хабр Карьера" in text
    assert keyboard.inline_keyboard[-1][0].callback_data == "auto_applications:page:0"
    assert keyboard.inline_keyboard[-1][1].callback_data == "auto_applications:page:20"


def test_long_history_titles_fit_telegram_limit_without_losing_links():
    urls = [f"https://hh.ru/vacancy/{index}" for index in range(10)]
    page = AutoApplicationsPage(
        items=[make_application(title="X" * 512, url=url) for url in urls],
        has_more=False,
        offset=0,
        page_size=10,
    )

    text, keyboard = present_auto_applications(page)
    visible_text = unescape(re.sub(r"<[^>]+>", "", text))

    assert len(visible_text) <= 4096
    assert len(keyboard.inline_keyboard) == 10
    assert [row[0].url for row in keyboard.inline_keyboard] == urls
    assert "…" in text
