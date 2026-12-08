from typing import Protocol

from packages.applications.models import Application, PlatformResult


class PreparationNeedsUser(Exception):
    pass


class PreparedApplication(Protocol):
    async def send(self) -> PlatformResult: ...

    async def close(self) -> None: ...


class Platform(Protocol):
    async def prepare(self, application: Application) -> PreparedApplication: ...
