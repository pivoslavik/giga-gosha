import asyncio

import pytest

from services.bot.backend.profile.models import ProfileSettings
from services.bot.backend.profile.service import ProfileService



class FakeProfileRepository:
    """Имитация репозитория без подключения к PostgreSQL."""

    def __init__(self):
        self.saved_settings = None
        self.save_calls = 0
        self.next_revision = 2
        self.settings = None
        self.lock = asyncio.Lock()

    async def save_settings(self, settings):
        self.save_calls += 1
        self.saved_settings = settings
        return self.next_revision

    async def get_settings_by_telegram_id(self, telegram_user_id):
        return self.settings

    async def create_user(self, telegram_user_id):
        self.settings = create_settings(
            telegram_user_id=telegram_user_id
        )
        return self.settings.user_id

    async def get_settings(self, user_id):
        return self.settings

    async def mutate_settings(self, telegram_user_id, mutation):
        async with self.lock:
            if self.settings is None:
                return None

            mutation(self.settings)

            self.settings.settings_revision += 1
            self.save_calls += 1

            return self.settings



def create_settings(**kwargs):
    data = {
        "user_id": "test-user-1",
        "telegram_user_id": 123456,
        "specializations": ["backend", "qa"],
        "city": "Москва",
        "willing_to_relocate": False,
        "preferred_schedules": ["fullDay"],
        "auto_apply_enabled": False,
        "settings_revision": 1,
    }
    data.update(kwargs)
    return ProfileSettings(**data)


def test_update_valid_settings():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)
        settings = create_settings()

        revision = await service.update_settings(settings)

        assert revision == 2
        assert settings.settings_revision == 2
        assert repository.save_calls == 1

    asyncio.run(run())


def test_unknown_specialization_rejected():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)
        settings = create_settings(specializations=["unknown"])

        with pytest.raises(ValueError, match="Неизвестные направления"):
            await service.update_settings(settings)

        assert repository.save_calls == 0

    asyncio.run(run())


def test_unknown_schedule_rejected():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)
        settings = create_settings(preferred_schedules=["unknown"])

        with pytest.raises(ValueError, match="Неизвестные графики"):
            await service.update_settings(settings)

        assert repository.save_calls == 0

    asyncio.run(run())


def test_duplicate_specializations_rejected():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)
        settings = create_settings(
            specializations=["backend", "backend"]
        )

        with pytest.raises(ValueError, match="не должны повторяться"):
            await service.update_settings(settings)

        assert repository.save_calls == 0

    asyncio.run(run())


def test_duplicate_schedules_rejected():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)
        settings = create_settings(
            preferred_schedules=["fullDay", "fullDay"]
        )

        with pytest.raises(ValueError, match="не должны повторяться"):
            await service.update_settings(settings)

        assert repository.save_calls == 0

    asyncio.run(run())


def test_empty_schedules_allowed():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)
        settings = create_settings(preferred_schedules=[])

        revision = await service.update_settings(settings)

        assert revision == 2
        assert repository.save_calls == 1

    asyncio.run(run())


def test_get_ml_payload():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)
        settings = create_settings()

        repository.settings = settings

        payload = await service.get_ml_payload(123456)

        assert payload == {
            "userId": "test-user-1",
            "specializations": ["backend", "qa"],
            "city": "Москва",
            "willingToRelocate": False,
            "preferredSchedules": ["fullDay"],
            "autoApplyEnabled": False,
        }

    asyncio.run(run())


def test_get_ml_payload_for_missing_user():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)

        payload = await service.get_ml_payload(999999)

        assert payload is None

    asyncio.run(run())


def test_auto_apply_without_specialization_rejected():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)

        settings = create_settings(
            specializations=[],
            auto_apply_enabled=True,
        )

        revision = await service.update_settings(settings)

        assert settings.specializations == []
        assert settings.auto_apply_enabled is False
        assert revision == 2
        assert repository.save_calls == 1

    asyncio.run(run())


def test_auto_apply_without_city_rejected():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)

        settings = create_settings(
            city="",
            auto_apply_enabled=True,
        )

        with pytest.raises(ValueError, match="город"):
            await service.update_settings(settings)

        assert repository.save_calls == 0

    asyncio.run(run())


def test_auto_apply_with_valid_profile_allowed():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)

        settings = create_settings(auto_apply_enabled=True)

        revision = await service.update_settings(settings)

        assert revision == 2
        assert settings.auto_apply_enabled is True
        assert repository.save_calls == 1

    asyncio.run(run())


def test_auto_apply_can_be_disabled_with_empty_profile():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)

        settings = create_settings(
            specializations=[],
            city="",
            auto_apply_enabled=False,
        )

        revision = await service.update_settings(settings)

        assert revision == 2
        assert repository.save_calls == 1

    asyncio.run(run())


def test_empty_specializations_disable_auto_apply():
    async def run():
        repository = FakeProfileRepository()
        service = ProfileService(repository)

        settings = create_settings(
            specializations=[],
            auto_apply_enabled=True,
        )

        revision = await service.update_settings(settings)

        assert settings.specializations == []
        assert settings.auto_apply_enabled is False
        assert revision == 2
        assert repository.save_calls == 1

    asyncio.run(run())


def test_concurrent_settings_updates_preserve_both_changes():
    async def run():
        repository = FakeProfileRepository()
        repository.settings = create_settings()

        service = ProfileService(repository)

        async def change_city():
            return await service.mutate_settings(
                123456,
                lambda settings: setattr(
                    settings,
                    "city",
                    "Балашиха",
                ),
            )

        async def change_relocation():
            return await service.mutate_settings(
                123456,
                lambda settings: setattr(
                    settings,
                    "willing_to_relocate",
                    True,
                ),
            )

        await asyncio.gather(
            change_city(),
            change_relocation(),
        )

        final_settings = repository.settings

        assert final_settings.city == "Балашиха"
        assert final_settings.willing_to_relocate is True
        assert final_settings.settings_revision == 3

    asyncio.run(run())
