from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from packages.contracts.profile import Schedule, Specialization


class ProfileSettings(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    user_id: int
    telegram_user_id: int
    specializations: list[Specialization] = Field(default_factory=list)
    city: str = ""
    willing_to_relocate: bool = False
    preferred_schedules: list[Schedule] = Field(default_factory=list)
    auto_apply_enabled: bool = False
    settings_revision: int = 1

    @field_validator("specializations", "preferred_schedules")
    @classmethod
    def validate_unique_options(cls, values):
        if len(values) != len(set(values)):
            raise ValueError("Selected options must be unique")
        return values

    @model_validator(mode="after")
    def validate_auto_apply(self):
        if self.auto_apply_enabled:
            if not self.specializations:
                raise ValueError("Select at least one specialization")
            if not self.city.strip():
                raise ValueError("Specify a city")
        return self

    def to_ml_payload(self) -> dict:
        return {
            "userId": str(self.user_id),
            "specializations": [item.value for item in self.specializations],
            "city": self.city,
            "willingToRelocate": self.willing_to_relocate,
            "preferredSchedules": [
                item.value for item in self.preferred_schedules
            ],
            "autoApplyEnabled": self.auto_apply_enabled,
        }
