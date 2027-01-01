from __future__ import annotations

import asyncio
import json
import random
import re
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from time import monotonic
from typing import Any
from urllib.parse import urlparse

from aiohttp import ClientSession
from bs4 import BeautifulSoup

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy
from services.parser.config import ParserConfig
from .base import Listing, VacancyParser, job_posting, parse_datetime, schedule_code

MOSCOW = timezone(timedelta(hours=3))
VACANCY_PATH = re.compile(r"/vacancy/([0-9]+)/?")


class HHParser(VacancyParser):
    """Read the search state embedded in hh.ru HTML and visit canonical cards."""

    source = PlatformSource.HH

    def __init__(
        self,
        session: ClientSession,
        config: ParserConfig,
        request_semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        super().__init__(session, config, request_semaphore)
        self._request_lock = asyncio.Lock()
        self._last_request_start: float | None = None

    @asynccontextmanager
    async def _request_slot(self) -> AsyncIterator[None]:
        # Search and detail pages share one clock. Habr can use the entire
        # shared semaphore while hh is waiting for its next request.
        async with self._request_lock:
            if self._last_request_start is not None:
                interval = random.uniform(
                    self.config.hh_request_interval_min_seconds,
                    self.config.hh_request_interval_max_seconds,
                )
                remaining = self._last_request_start + interval - monotonic()
                if remaining > 0:
                    await asyncio.sleep(remaining)
            async with self._request_semaphore:
                self._last_request_start = monotonic()
                yield

    async def _iter_details(
        self, candidates: list[Listing]
    ) -> AsyncGenerator[Vacancy | None, None]:
        # Let the pipeline persist each card before issuing another request.
        # A CAPTCHA then leaves no queued hh requests to cancel.
        for item in candidates:
            yield await self._load_detail(item)

    async def _pages(
        self, published_from: datetime, page_size: int, max_pages: int
    ) -> AsyncIterator[list[Listing]]:
        first = published_from.astimezone(MOSCOW).date()
        last = datetime.now(MOSCOW).date()
        async for page in self._range(
            first, last, self.config.hh_professional_role_ids, page_size, max_pages
        ):
            yield page

    async def _range(
        self, first: date, last: date, roles: list[int], page_size: int, max_pages: int
    ) -> AsyncIterator[list[Listing]]:
        page = 0
        while page < max_pages:
            params = [
                ("search_field", "name"),
                ("search_field", "company_name"),
                ("search_field", "description"),
                ("items_on_page", str(page_size)),
                ("page", str(page)),
                ("order_by", "publication_time"),
                ("date_from", first.strftime("%d.%m.%Y")),
                ("date_to", last.strftime("%d.%m.%Y")),
                *(("professional_role", str(role)) for role in roles),
            ]
            html = await self._get_html(self.config.hh_search_url, params=params)
            items, paging, total = self._parse_page(html)
            if not items:
                return
            yield items
            following = paging.get("next") or {}
            # hh includes promoted cards outside the date window. Its count
            # and paging limit refer to regular results only.
            last_page = (paging.get("lastPage") or {}).get("page")
            limit = (
                min(max_pages, last_page + 1)
                if isinstance(last_page, int)
                else max_pages
            )
            if total > limit * page_size:
                break
            if following.get("disabled"):
                if total <= (page + 1) * page_size:
                    return
                break
            next_page = following.get("page", page + 1)
            if next_page <= page:
                raise RuntimeError("hh pagination did not advance")
            page = next_page
        # The site caps deep searches. Split on inclusive Moscow calendar
        # dates first, and by role if a single day still hits that cap.
        if first < last:
            mid = first + (last - first) // 2
            parts = [(mid + timedelta(days=1), last, roles), (first, mid, roles)]
        elif len(roles) > 1:
            half = len(roles) // 2
            parts = [(first, last, roles[:half]), (first, last, roles[half:])]
        else:
            raise RuntimeError(f"Incomplete hh results for {first}, role {roles[0]}")
        for start, end, subset in parts:
            async for group in self._range(start, end, subset, page_size, max_pages):
                yield group

    def _parse_page(self, html: str) -> tuple[list[Listing], dict[str, Any], int]:
        soup = BeautifulSoup(html, "html.parser")
        template = soup.select_one("template#HH-Lux-InitialState")
        if template is not None:
            state = json.loads(template.string or template.decode_contents())
            result = state.get("vacancySearchResult") or {}
            rows = result.get("vacancies")
            if not isinstance(rows, list):
                raise RuntimeError("Unrecognized hh search state")
            total = int(result.get("totalResults") or 0)
            if not rows and total:
                raise RuntimeError("Empty hh page with non-empty results")
            items = [self._listing(row) for row in rows]
            return items, result.get("paging") or {"next": {"disabled": True}}, total

        # Older server-rendered search pages have no embedded state.
        items = []
        for link in soup.select('a[href*="/vacancy/"]'):
            match = VACANCY_PATH.fullmatch(urlparse(link["href"]).path)
            title = link.get_text(" ", strip=True)
            if not match or not title:
                continue
            card = (
                link.find_parent(
                    attrs={"data-qa": re.compile("^(vacancy-serp__vacancy|serp-item)")}
                )
                or link.parent
            )
            city = card.select_one('[data-qa="vacancy-serp__vacancy-address"]')
            time = card.find("time")
            items.append(
                self._listing(
                    {
                        "vacancyId": match.group(1),
                        "name": title,
                        "area": {
                            "name": city.get_text(" ", strip=True) if city else None
                        },
                        "publicationTime": time.get("datetime") if time else None,
                    }
                )
            )
        if not items and not any(
            marker in soup.get_text(" ", strip=True).casefold()
            for marker in (
                "ничего не найдено",
                "вакансий не найдено",
                "нет подходящих вакансий",
            )
        ):
            raise RuntimeError(
                "hh.ru search HTML did not contain recognizable vacancy cards"
            )
        return (
            items,
            {"next": {"disabled": not soup.select_one('[data-qa="pager-next"]')}},
            0,
        )

    def _listing(self, row: dict[str, Any]) -> Listing:
        key = str(row["vacancyId"])
        if not key.isascii() or not key.isdecimal():
            raise ValueError("Invalid hh vacancy ID")
        formats = self._values(row, "workFormats")
        days = self._values(row, "workScheduleByDays")
        schedule = schedule_code(row.get("@workSchedule"))
        if not schedule and len(days) == 1:
            schedule = schedule_code(days[0])
        return {
            "external_id": key,
            "url": f"{self.config.hh_base_url.rstrip('/')}/vacancy/{key}",
            "title": row["name"],
            "city": (row.get("area") or {}).get("name"),
            "published_at": parse_datetime(row.get("publicationTime")),
            "changed_at": parse_datetime(row.get("lastChangeTime")),
            "work_format": self._work_format(" ".join(formats)),
            "schedule": schedule,
        }

    @staticmethod
    def _values(row: dict[str, Any], field: str) -> list[str]:
        values = []
        for group in row.get(field) or []:
            if isinstance(group, str):
                values.append(group)
            elif isinstance(group, dict):
                values.extend(group.get(field + "Element") or [])
        return values

    @staticmethod
    def _work_format(value: str) -> str | None:
        text = " ".join(value.casefold().replace("ё", "е").split())
        for code, markers in (
            ("hybrid", ("гибрид", "hybrid")),
            ("remote", ("удален", "remote")),
            ("office", ("офис", "на месте", "on_site")),
        ):
            if any(marker in text for marker in markers):
                return code
        return None

    async def _fetch_details(self, item: Listing) -> Vacancy:
        soup = BeautifulSoup(await self._get_html(item["url"]), "html.parser")
        description = soup.select_one(
            '[data-qa="vacancy-description"], .vacancy-description'
        )
        if not description:
            raise ValueError("Missing hh vacancy description")

        def text(selector: str) -> str:
            node = soup.select_one(selector)
            return node.get_text(" ", strip=True) if node else ""

        work = text(
            '[data-qa="work-formats-text"], [data-qa*="vacancy-view-work-format"], [data-qa*="vacancy-view-work-location"]'
        )
        schedule = text(
            '[data-qa="work-schedule-by-days-text"], [data-qa="vacancy-view-schedule"], [data-qa="vacancy-view-employment-mode"]'
        )
        return Vacancy(
            vacancyId=f"hh:{item['external_id']}",
            source=self.source,
            externalId=item["external_id"],
            url=item["url"],
            title=text('h1[data-qa="vacancy-title"]') or item["title"],
            responsibilities=description.get_text("\n", strip=True),
            publishedAt=item["published_at"]
            or parse_datetime(job_posting(soup).get("datePosted")),
            city=item["city"] or text('[data-qa*="vacancy-view-location"]') or None,
            workFormat=item["work_format"] or self._work_format(work),
            schedule=item["schedule"] or schedule_code(schedule),
        )
