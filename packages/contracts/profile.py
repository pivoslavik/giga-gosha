"""
Общие контракты профиля Giga Gosha.

Используются сервисами bot, ML и parser.
"""

SPECIALIZATIONS = {
    "backend": "Backend-разработка",
    "frontend": "Frontend-разработка",
    "fullstack": "Fullstack-разработка",
    "qa": "Тестирование (QA)",
    "devops": "DevOps",
    "data_science": "Data Science",
    "data_analytics": "Аналитика данных",
    "mobile": "Мобильная разработка",
    "design": "Дизайн",
}

SCHEDULES = {
    "fullDay": "Полный день",
    "shift": "Сменный график",
    "flexible": "Гибкий график",
    "flyInFlyOut": "Вахтовый метод",
}


def is_valid_specialization(code: str) -> bool:
    return code in SPECIALIZATIONS


def is_valid_schedule(code: str) -> bool:
    return code in SCHEDULES


def validate_specializations(codes: list[str]) -> None:
    if not codes:
        raise ValueError("Выберите хотя бы одно направление")

    unknown = set(codes) - SPECIALIZATIONS.keys()

    if unknown:
        raise ValueError(
            f"Неизвестные направления: {', '.join(sorted(unknown))}"
        )


def validate_schedules(codes: list[str]) -> None:
    unknown = set(codes) - SCHEDULES.keys()

    if unknown:
        raise ValueError(
            f"Неизвестные графики: {', '.join(sorted(unknown))}"
        )