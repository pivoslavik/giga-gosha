from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from packages.platforms import PlatformSource
from services.bot.backend.resumes.models import ResumeSummary

PLATFORM_NAMES = {
    PlatformSource.HH: "hh.ru",
    PlatformSource.HABR: "Хабр Карьера",
}


def resumes_keyboard(
    resumes: list[ResumeSummary],
) -> InlineKeyboardMarkup:
    by_source = {resume.source: resume for resume in resumes}
    rows = []
    for source in PlatformSource:
        resume = by_source.get(source)
        if resume is None:
            label = f"{PLATFORM_NAMES[source]} — загрузить"
        else:
            label = f"{PLATFORM_NAMES[source]} — {resume.title}"
        rows.append(
            [
                InlineKeyboardButton(
                    text=label[:64],
                    callback_data=f"resumes:upload:{source.value}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)
