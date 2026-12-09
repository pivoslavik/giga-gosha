from typing import Protocol

from packages.applications.models import Application, ApplicationAction, PlatformResult


class PreparationNeedsUser(Exception):
    def __init__(self, action: ApplicationAction) -> None:
        super().__init__(action.reason)
        self.action = action


class PreparedApplication(Protocol):
    async def send(self) -> PlatformResult: ...

    async def close(self) -> None: ...


class Platform(Protocol):
    async def prepare(self, application: Application) -> PreparedApplication: ...
