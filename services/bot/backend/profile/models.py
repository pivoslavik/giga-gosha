from dataclasses import dataclass, field


@dataclass
class ProfileSettings:
    user_id: str
    telegram_user_id: int

    specializations: list[str] = field(default_factory=list)
    city: str = ""
    willing_to_relocate: bool = False
    preferred_schedules: list[str] = field(default_factory=list)
    auto_apply_enabled: bool = False

    settings_revision: int = 1

    def validate_for_search(self) -> None:
        if not self.specializations:
            raise ValueError("Выберите хотя бы одно направление")

        if not self.city.strip():
            raise ValueError("Укажите город")

    def to_ml_payload(self) -> dict:
        """Формирует настройки в формате контракта Issue #7."""
        return {
            "userId": self.user_id,
            "specializations": self.specializations,
            "city": self.city,
            "willingToRelocate": self.willing_to_relocate,
            "preferredSchedules": self.preferred_schedules,
            "autoApplyEnabled": self.auto_apply_enabled,
        }