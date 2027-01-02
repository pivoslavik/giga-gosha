import os
from datetime import datetime
from zoneinfo import ZoneInfo

APP_TIMEZONE = ZoneInfo(os.getenv("APP_TIMEZONE", "Europe/Moscow"))
TIMEZONE_LABEL = "МСК" if APP_TIMEZONE.key == "Europe/Moscow" else APP_TIMEZONE.key


def in_working_hours(now: datetime) -> bool:
    return 9 <= now.astimezone(APP_TIMEZONE).hour < 19
