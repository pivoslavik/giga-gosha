from enum import StrEnum


class Specialization(StrEnum):
    DEVELOPMENT = "development"
    TESTING = "testing"
    ANALYTICS = "analytics"
    DESIGN = "design"
    MANAGEMENT = "management"
    INFORMATION_SECURITY = "information_security"
    TOP_MANAGEMENT = "top_management"
    ML = "ml"
    SUPPORT = "support"
    MARKETING = "marketing"
    ADMINISTRATION = "administration"
    CONTENT = "content"
    SALES = "sales"
    HR = "hr"


class Schedule(StrEnum):
    FULL_DAY = "fullDay"
    SHIFT = "shift"
    FLEXIBLE = "flexible"
    FLY_IN_FLY_OUT = "flyInFlyOut"


SPECIALIZATIONS = {
    Specialization.DEVELOPMENT: "Разработка",
    Specialization.TESTING: "Тестирование",
    Specialization.ANALYTICS: "Аналитика",
    Specialization.DESIGN: "Дизайн",
    Specialization.MANAGEMENT: "Менеджмент",
    Specialization.INFORMATION_SECURITY: "Информационная безопасность",
    Specialization.TOP_MANAGEMENT: "Топ-менеджмент",
    Specialization.ML: "ML",
    Specialization.SUPPORT: "Поддержка",
    Specialization.MARKETING: "Маркетинг",
    Specialization.ADMINISTRATION: "Администрирование",
    Specialization.CONTENT: "Контент",
    Specialization.SALES: "Продажи",
    Specialization.HR: "HR",
}

SCHEDULES = {
    Schedule.FULL_DAY: "Полный день",
    Schedule.SHIFT: "Сменный график",
    Schedule.FLEXIBLE: "Гибкий график",
    Schedule.FLY_IN_FLY_OUT: "Вахта",
}
