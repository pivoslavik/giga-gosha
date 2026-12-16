from collections.abc import AsyncIterator
from datetime import datetime
from typing import Protocol

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy


class VacancyParser(Protocol):
    source: PlatformSource

    def iter_vacancies(
        self,
        published_from: datetime,
        page_size: int,
        max_pages: int,
    ) -> AsyncIterator[Vacancy]: ...
