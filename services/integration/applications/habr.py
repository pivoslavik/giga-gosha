from packages.applications.models import Application, ApplicationAction
from packages.platforms import PlatformSource

from .platform import PreparationNeedsUser, PreparedApplication
from .preparation import (
    ApplicationPreparation,
    PlatformGateway,
    PreparedWithLetter,
    vacancy_url,
)


class HabrPlatform:
    def __init__(
        self,
        preparation: ApplicationPreparation,
        gateway: PlatformGateway | None = None,
    ) -> None:
        self._preparation = preparation
        self._gateway = gateway

    async def prepare(self, application: Application) -> PreparedApplication:
        if application.source != PlatformSource.HABR:
            raise ValueError("Habr adapter received another source")
        url = vacancy_url(application)
        letter = await self._preparation.cover_letter(application)
        if self._gateway is None:
            raise PreparationNeedsUser(
                ApplicationAction(
                    reason="manual_submission_required",
                    vacancy_url=url,
                    cover_letter=letter,
                    instructions=(
                        "Завершите отклик на Хабр Карьере. Если площадка "
                        "запросит PDF, прикрепите свой файл. Открытие ссылки "
                        "не подтверждает отправку."
                    ),
                )
            )
        try:
            prepared = await self._gateway.prepare(application, letter)
        except PreparationNeedsUser as error:
            raise PreparationNeedsUser(
                error.action.model_copy(
                    update={"cover_letter": letter, "vacancy_url": url}
                )
            ) from error
        return PreparedWithLetter(prepared, letter, url)
