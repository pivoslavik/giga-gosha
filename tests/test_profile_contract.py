from packages.contracts.profile import (
    SCHEDULES,
    SPECIALIZATIONS,
    Schedule,
    Specialization,
)


def test_all_reviewed_specialization_categories_are_available():
    assert len(SPECIALIZATIONS) == 14
    assert set(SPECIALIZATIONS.values()) == {
        "Разработка",
        "Тестирование",
        "Аналитика",
        "Дизайн",
        "Менеджмент",
        "Информационная безопасность",
        "Топ-менеджмент",
        "ML",
        "Поддержка",
        "Маркетинг",
        "Администрирование",
        "Контент",
        "Продажи",
        "HR",
    }


def test_schedule_labels():
    assert SCHEDULES[Schedule.FULL_DAY] == "Полный день"
    assert SCHEDULES[Schedule.SHIFT] == "Сменный график"
    assert SCHEDULES[Schedule.FLEXIBLE] == "Гибкий график"
    assert SCHEDULES[Schedule.FLY_IN_FLY_OUT] == "Вахта"


def test_specialization_values_are_stable():
    assert Specialization.DEVELOPMENT.value == "development"
    assert Specialization.INFORMATION_SECURITY.value == "information_security"
