from packages.applications.models import Application, ApplicationAction
from packages.platforms import PlatformSource

from .platform import PreparationNeedsUser, PreparedApplication
from .preparation import (
    ApplicationPreparation,
    PlatformGateway,
    PreparedWithLetter,
    vacancy_url,
)


class HHPlatform:
    def __init__(
        self,
        preparation: ApplicationPreparation,
        gateway: PlatformGateway | None = None,
        *,
        auto_apply_enabled: bool = False,
    ) -> None:
        self._preparation = preparation
        self._gateway = gateway
        self._auto_apply_enabled = auto_apply_enabled

    async def prepare(self, application: Application) -> PreparedApplication:
        if application.source != PlatformSource.HH:
            raise ValueError("HH adapter received another source")
        url = vacancy_url(application)
        letter = await self._preparation.cover_letter(application)
        if not self._auto_apply_enabled or self._gateway is None:
            raise PreparationNeedsUser(
                ApplicationAction(
                    reason="manual_submission_required",
                    vacancy_url=url,
                    cover_letter=letter,
                    instructions=(
                        "Откройте вакансию на hh.ru, выберите резюме "
                        "и завершите отклик. Открытие ссылки "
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
