from __future__ import annotations

import asyncio
import json
import logging
from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, aclosing
from datetime import datetime, timezone
from typing import Any

from aiohttp import ClientSession
from bs4 import BeautifulSoup

from packages.contracts.profile import SCHEDULES, Schedule
from packages.platforms import PlatformSource
from packages.vacancies import Vacancy
from services.parser.config import ParserConfig

logger = logging.getLogger(__name__)
Listing = dict[str, Any]
SelectDetails = Callable[[list[Listing]], Awaitable[list[Listing]]]


class SourceAccessError(RuntimeError):
    """The source requested a human check. Do not complete this pass."""


def parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, dict):
        value = value.get("$") or value.get("@timestamp")
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return (
        parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    ).astimezone(timezone.utc)


def schedule_code(value: str | None) -> Schedule | None:
    # Employment (full_time/part_time) is distinct from the daily schedule.
    value = (value or "").strip().casefold().removeprefix("график:").strip()
    for code, label in SCHEDULES.items():
        if value in (code.value.casefold(), label.casefold()):
            return code
    return {
        "5/2": Schedule.FULL_DAY,
        "five_on_two_off": Schedule.FULL_DAY,
        "2/2": Schedule.SHIFT,
        "two_on_two_off": Schedule.SHIFT,
        "вахтовый метод": Schedule.FLY_IN_FLY_OUT,
    }.get(value)


def job_posting(soup: BeautifulSoup) -> dict[str, Any]:
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or script.get_text())
        except (TypeError, json.JSONDecodeError):
            continue
        candidates = data if isinstance(data, list) else [data]
        for item in candidates:
            if not isinstance(item, dict):
                continue
            graph = item.get("@graph")
            for candidate in [item, *(graph if isinstance(graph, list) else [])]:
                if not isinstance(candidate, dict):
                    continue
                kind = candidate.get("@type")
                types = kind if isinstance(kind, list) else [kind]
                if any(
                    str(t).rsplit("/", 1)[-1].rsplit("#", 1)[-1] == "JobPosting"
                    for t in types
                ):
                    return candidate
    return {}


class VacancyParser(ABC):
    source: PlatformSource

    def __init__(
        self,
        session: ClientSession,
        config: ParserConfig,
        request_semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self.session = session
        self.config = config
        self._request_semaphore = request_semaphore or asyncio.Semaphore(
            config.max_concurrent_requests
        )

    async def iter_vacancies(
        self,
        published_from: datetime,
        page_size: int,
        max_pages: int,
        *,
        select_details: SelectDetails | None = None,
    ) -> AsyncGenerator[Vacancy, None]:
        seen: set[str] = set()
        attempted = succeeded = 0
        async for page in self._pages(published_from, page_size, max_pages):
            candidates = []
            for item in page:
                key = item["external_id"]
                if key in seen:
                    continue
                if (
                    item["published_at"] is not None
                    and item["published_at"] < published_from
                ):
                    continue
                seen.add(key)
                candidates.append(item)
            if candidates and select_details:
                candidates = await select_details(candidates)
            attempted += len(candidates)
            async with aclosing(self._iter_details(candidates)) as details:
                async for result in details:
                    if result is None:
                        continue
                    if result.published_at is None:
                        logger.warning(
                            "Missing publication date for %s", result.vacancy_id
                        )
                        continue
                    succeeded += 1
                    if result.published_at >= published_from:
                        yield result
        if attempted and not succeeded:
            raise RuntimeError(
                f"All {attempted} {self.source.value} vacancy cards failed"
            )

    async def _load_detail(self, item: Listing) -> Vacancy | None:
        try:
            return await self._fetch_details(item)
        except SourceAccessError:
            raise
        except Exception as error:
            logger.warning(
                "Skipping %s:%s: %s", self.source.value, item["external_id"], error
            )
            return None

    async def _iter_details(
        self, candidates: list[Listing]
    ) -> AsyncGenerator[Vacancy | None, None]:
        tasks = [asyncio.create_task(self._load_detail(item)) for item in candidates]
        try:
            for done in asyncio.as_completed(tasks):
                yield await done
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    @abstractmethod
    def _pages(
        self, published_from: datetime, page_size: int, max_pages: int
    ) -> AsyncIterator[list[Listing]]: ...

    @abstractmethod
    async def _fetch_details(self, item: Listing) -> Vacancy: ...

    def _request_slot(self) -> AbstractAsyncContextManager:
        return self._request_semaphore

    async def _get_html(
        self, url: str, *, params: list[tuple[str, str]] | None = None
    ) -> str:
        async with self._request_slot():
            async with self.session.get(
                url, params=params, headers={"User-Agent": self.config.http_user_agent}
            ) as response:
                if "captcha" in response.url.path.casefold().split("/"):
                    raise SourceAccessError(
                        f"{self.source.value} redirected to CAPTCHA"
                    )
                html = await response.text()
                lowered = html.casefold()
                if (
                    "доступ ограничен" in lowered
                    or "проверка браузера" in lowered
                    or "подтвердите, что вы не робот" in lowered
                    or (
                        "captcha" in lowered
                        and "vacancy" not in lowered
                        and "jobposting" not in lowered
                    )
                ):
                    raise SourceAccessError(
                        f"{self.source.value} returned an access-check page"
                    )
                response.raise_for_status()
                return html
