from html import escape
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from packages.platforms import PlatformSource
from services.bot.backend.applications.models import AutoApplicationsPage

MOSCOW = ZoneInfo("Europe/Moscow")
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
        sent_at = item.sent_at.astimezone(MOSCOW)
        lines.append(f"{index}. <b>{escape(item.title)}</b>")
        lines.append(f"Площадка: {PLATFORM_NAMES[item.source]}")
        lines.append(f"Подтверждено: {sent_at:%d.%m.%Y %H:%M} МСК")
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
