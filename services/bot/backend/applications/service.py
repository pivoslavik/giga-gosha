from services.bot.backend.applications.models import AutoApplicationsPage
from services.bot.backend.applications.repository import AutoApplicationsRepository


class AutoApplicationsService:
    def __init__(self, repository: AutoApplicationsRepository) -> None:
        self.repository = repository

    async def list_confirmed_auto(
        self,
        telegram_id: int,
        *,
        offset: int = 0,
        page_size: int = 10,
    ) -> AutoApplicationsPage:
        return await self.repository.list_confirmed_auto(
            telegram_id,
            offset=offset,
            page_size=page_size,
        )
