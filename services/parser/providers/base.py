from collections.abc import AsyncIterator
from datetime import datetime
from typing import Protocol

from packages.vacancies import Vacancy


class VacancyProvider(Protocol):
    async def search(
        self,
        query: str,
        published_from: datetime,
        per_page: int,
        max_pages: int,
        known_ids: set[str] | None = None,
    ) -> AsyncIterator[Vacancy]: ...
