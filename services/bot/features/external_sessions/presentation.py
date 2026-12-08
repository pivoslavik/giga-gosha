from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from packages.platforms import PlatformSource

NAMES = {"hh": "HeadHunter", "habr": "Хабр Карьера"}
ACTIVE = {"queued", "starting", "ready"}


def platform_menu():
    rows = []
    for source in PlatformSource:
        title = NAMES[source.value]
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"{title}: войти",
                    callback_data=f"external_session:{source.value}",
                )
            ]
        )
        rows.append(
            [
                InlineKeyboardButton(
                    text="Открыть сохранённую",
                    callback_data=f"external_session:restore:{source.value}",
                ),
                InlineKeyboardButton(
                    text="Проверить вход",
                    callback_data=f"external_session:check_auth:{source.value}",
                ),
                InlineKeyboardButton(
                    text="Удалить",
                    callback_data=f"external_session:delete:{source.value}",
                ),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def present(job):
    status = job["status"]
    messages = {
        "queued": "Ожидание свободного браузера.",
        "starting": "Запускаю браузер…",
        "ready": "Браузер готов. Откройте ссылку на компьютере с Docker:",
        "saved": "Сессия браузера сохранена. Браузер закрыт.",
        "checked": "Сохранённая авторизация действительна.",
        "deleted": "Сессия браузера удалена.",
        "cancelled": "Задание отменено.",
        "expired": "Время ожидания или работы сессии истекло.",
        "failed": "Не удалось выполнить задание.",
        "interrupted": "Связь с браузером потеряна. Повторно задание не запускалось.",
    }
    text = NAMES[job["source"]] + "\n" + messages.get(status, "Статус неизвестен.")
    if job.get("cancel_requested") and status in ACTIVE:
        text = NAMES[job["source"]] + "\nЗавершаю задание…"
    elif status == "ready" and job.get("ready_url"):
        text += "\n\n" + job["ready_url"]
    if status == "failed" and job.get("error_code") == "auth_probe_missing":
        text += "\nСначала настройте проверку входа для этой площадки."
    if job.get("error_code") == "needs_login":
        text += "\nНужно подключить аккаунт заново."
    if status in ACTIVE:
        buttons = [
            [
                InlineKeyboardButton(
                    text="Отменить", callback_data=f'browser_job:cancel:{job["id"]}'
                )
            ]
        ]
        if status == "ready" and not job.get("cancel_requested"):
            buttons.insert(
                0,
                [
                    InlineKeyboardButton(
                        text="Сохранить и завершить",
                        callback_data=f'browser_job:save:{job["id"]}',
                    )
                ],
            )
    else:
        buttons = [
            [
                InlineKeyboardButton(
                    text="Выбрать площадку", callback_data="external_session:menu"
                )
            ]
        ]
    return text, InlineKeyboardMarkup(inline_keyboard=buttons)
