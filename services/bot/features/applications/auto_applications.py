from html import escape

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from packages.runtime.timezone import APP_TIMEZONE, TIMEZONE_LABEL
from packages.platforms import PlatformSource
from services.bot.backend.applications.models import AutoApplicationsPage

MAX_DISPLAY_TITLE_LENGTH = 120
PLATFORM_NAMES = {
    PlatformSource.HH: "hh.ru",
    PlatformSource.HABR: "Хабр Карьера",
}


def present_auto_applications(
    page: AutoApplicationsPage,
) -> tuple[str, InlineKeyboardMarkup | None]:
    if not page.items:
        if page.offset == 0:
            return "Подтверждённых автооткликов пока нет", None
        return "На этой странице больше нет автооткликов.", None

    lines = ["<b>Подтверждённые автоотклики</b>", ""]
    buttons = []
    for index, item in enumerate(page.items, start=page.offset + 1):
        sent_at = item.sent_at.astimezone(APP_TIMEZONE)
        display_title = item.title
        if len(display_title) > MAX_DISPLAY_TITLE_LENGTH:
            display_title = display_title[: MAX_DISPLAY_TITLE_LENGTH - 1].rstrip() + "…"
        lines.append(f"{index}. <b>{escape(display_title)}</b>")
        lines.append(f"Площадка: {PLATFORM_NAMES[item.source]}")
        lines.append(f"Подтверждено: {sent_at:%d.%m.%Y %H:%M} {TIMEZONE_LABEL}")
        lines.append("")
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"Открыть · {item.title}"[:64],
                    url=str(item.url),
                )
            ]
        )

    navigation = []
    if page.offset > 0:
        navigation.append(
            InlineKeyboardButton(
                text="← Назад",
                callback_data=f"auto_applications:page:{max(page.offset - page.page_size, 0)}",
            )
        )
    if page.has_more:
        navigation.append(
            InlineKeyboardButton(
                text="Дальше →",
                callback_data=f"auto_applications:page:{page.offset + page.page_size}",
            )
        )
    if navigation:
        buttons.append(navigation)

    lines.append(f"Страница {page.offset // page.page_size + 1}")
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)
