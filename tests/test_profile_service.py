import asyncio

import pytest
from pydantic import ValidationError

from packages.contracts.profile import Schedule, Specialization
from services.bot.backend.profile.models import ProfileSettings
from services.bot.backend.profile.service import ProfileService


def make_profile(**changes):
    data = {
        "user_id": 17,
        "telegram_user_id": 123456,
        "specializations": [Specialization.DEVELOPMENT],
        "city": "Москва",
        "willing_to_relocate": False,
        "preferred_schedules": [Schedule.FULL_DAY],
        "auto_apply_enabled": False,
        "settings_revision": 1,
    }
    data.update(changes)
    return ProfileSettings(**data)


class FakeProfileRepository:
    def __init__(self):
        self.profile = None
        self.updated = None

    async def create_user(self, telegram_id):
        self.profile = make_profile(telegram_user_id=telegram_id).model_dump()
        return self.profile["user_id"]

    async def get_user_id(self, telegram_id):
        if self.profile and self.profile["telegram_user_id"] == telegram_id:
            return self.profile["user_id"]
        return None

    async def get_profile(self, user_id):
        if self.profile and self.profile["user_id"] == user_id:
            return self.profile.copy()
        return None

    async def update_profile(self, settings):
        self.updated = settings.model_copy()
        self.updated.settings_revision += 1
        self.profile = self.updated.model_dump()
        return self.updated.settings_revision


def test_registration_uses_database_user_id():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)

        profile = await service.register_user(123456)

        assert profile.user_id == 17
        assert profile.telegram_user_id == 123456

    asyncio.run(run())


def test_settings_are_loaded_by_user_id():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)
        await service.register_user(123456)

        profile = await service.get_profile(17)

        assert profile.user_id == 17
        assert profile.specializations == [Specialization.DEVELOPMENT]

    asyncio.run(run())


def test_profile_update_uses_one_repository_update():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)
        profile = await service.register_user(123456)
        profile.city = "Казань"

        updated = await service.update_profile(profile)

        assert updated.city == "Казань"
        assert updated.settings_revision == 2
        assert repository.updated.city == "Казань"

    asyncio.run(run())


def test_ml_payload_uses_contract_values():
    profile = make_profile(
        specializations=[Specialization.DEVELOPMENT, Specialization.ML],
        preferred_schedules=[Schedule.FULL_DAY, Schedule.FLEXIBLE],
        auto_apply_enabled=True,
    )

    assert profile.to_ml_payload() == {
        "userId": "17",
        "specializations": ["development", "ml"],
        "city": "Москва",
        "willingToRelocate": False,
        "preferredSchedules": ["fullDay", "flexible"],
        "autoApplyEnabled": True,
    }


def test_invalid_specialization_is_rejected():
    with pytest.raises(ValidationError):
        make_profile(specializations=["unknown"])


def test_invalid_schedule_is_rejected():
    with pytest.raises(ValidationError):
        make_profile(preferred_schedules=["unknown"])


def test_duplicate_options_are_rejected():
    with pytest.raises(ValidationError):
        make_profile(
            specializations=[
                Specialization.DEVELOPMENT,
                Specialization.DEVELOPMENT,
            ]
        )


def test_auto_apply_requires_a_specialization():
    with pytest.raises(ValidationError):
        make_profile(specializations=[], auto_apply_enabled=True)


def test_auto_apply_requires_a_city():
    with pytest.raises(ValidationError):
        make_profile(city="", auto_apply_enabled=True)


def test_auto_apply_can_be_disabled_without_profile_data():
    profile = make_profile(
        specializations=[],
        city="",
        auto_apply_enabled=False,
    )
    assert profile.auto_apply_enabled is False
