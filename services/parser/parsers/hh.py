from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

from aiohttp import ClientSession
from bs4 import BeautifulSoup, Tag

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy
from services.parser.config import ParserConfig

logger = logging.getLogger(__name__)
VACANCY_ID_PATTERN = re.compile(r"/vacancy/(\d+)(?:[/?#]|$)")


class HHParser:
    """Read hh.ru listing and detail pages as HTML, never via the HH API."""

    source = PlatformSource.HH

    def __init__(
        self,
        session: ClientSession,
        config: ParserConfig,
        request_semaphore: asyncio.Semaphore | None = None,
    ) -> None:
        self.session = session
        self.config = config
        self._request_semaphore = (
            request_semaphore
            if request_semaphore is not None
            else asyncio.Semaphore(config.max_concurrent_requests)
        )

    async def iter_vacancies(
        self,
        published_from: datetime,
        page_size: int,
        max_pages: int,
    ) -> AsyncIterator[Vacancy]:
        """Yield every vacancy in the rolling window, including known vacancies.

        The repository decides whether an item is new or a changed revision.
        Keeping that decision out of the parser is important: a known vacancy
        must still have its detail page re-read so edits can be detected.
        """
        seen_external_ids: set[str] = set()
        for page in range(max_pages):
            html = await self._get_html(
                self.config.hh_search_url,
                params=self._search_params(page, page_size),
            )
            listings = self._parse_listing_page(html)
            if not listings:
                if self._is_empty_results(html):
                    break
                raise RuntimeError(
                    "hh.ru search HTML did not contain recognizable vacancy cards "
                    f"on page {page + 1}"
                )

            in_window: list[dict[str, Any]] = []
            page_items: list[dict[str, Any]] = []
            old_items = 0
            for item in listings:
                external_id = item["external_id"]
                if external_id in seen_external_ids:
                    continue
                seen_external_ids.add(external_id)
                page_items.append(item)
                published_at = item["published_at"]
                if published_at is not None and published_at < published_from:
                    old_items += 1
                    continue
                in_window.append(item)

            if not in_window:
                if page_items and old_items == len(page_items):
                    break
                if not page_items:
                    continue

            # gather() schedules the page's detail requests concurrently;
            # the shared semaphore limits actual in-flight HTTP requests.
            results = await asyncio.gather(
                *(self._fetch_details(item) for item in in_window),
                return_exceptions=True,
            )
            for item, result in zip(in_window, results, strict=True):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                if isinstance(result, Exception):
                    logger.warning(
                        "Skipping hh vacancy %s because its detail page failed: %s",
                        item["external_id"],
                        result,
                    )
                    continue
                yield result

    def _search_params(self, page: int, page_size: int) -> list[tuple[str, str]]:
        """Use the site's IT role filters; deliberately do not invent keywords."""
        params = [
            ("search_field", "name"),
            ("search_field", "company_name"),
            ("search_field", "description"),
            ("items_on_page", str(min(page_size, 100))),
            ("page", str(page)),
            ("order_by", "publication_time"),
        ]
        params.extend(
            ("professional_role", str(role_id))
            for role_id in self.config.hh_professional_role_ids
        )
        return params

    async def _get_html(
        self, url: str, *, params: list[tuple[str, str]] | None = None
    ) -> str:
        async with self._request_semaphore:
            async with self.session.get(
                url,
                params=params,
                headers={"User-Agent": self.config.http_user_agent},
            ) as response:
                response.raise_for_status()
                html = await response.text()

        lowered = html.casefold()
        if "доступ ограничен" in lowered or (
            "captcha" in lowered and "vacancy" not in lowered
        ):
            raise RuntimeError("hh.ru returned an access-check page")
        return html

    def _parse_listing_page(self, html: str) -> list[dict[str, Any]]:
        soup = BeautifulSoup(html, "html.parser")
        cards: list[Tag] = []
        selectors = (
            '[data-qa="vacancy-serp__vacancy"]',
            '[data-qa="vacancy-serp__vacancy_active"]',
            '[data-qa="serp-item"]',
            "div.serp-item",
        )
        for selector in selectors:
            cards.extend(soup.select(selector))

        if not cards:
            cards = self._cards_from_title_links(soup)

        parsed: dict[str, dict[str, Any]] = {}
        for card in cards:
            link = card.select_one(
                'a[data-qa="serp-item__title"], '
                'a[data-qa="vacancy-serp__vacancy-title"], '
                'h2 a[href*="/vacancy/"]'
            )
            if link is None:
                link = next(
                    (
                        anchor
                        for anchor in card.select('a[href*="/vacancy/"]')
                        if anchor.get_text(" ", strip=True)
                    ),
                    None,
                )
            if link is None:
                continue

            href = str(link.get("href") or "")
            match = VACANCY_ID_PATTERN.search(urlparse(href).path)
            title = link.get_text(" ", strip=True)
            if match is None or not title:
                continue

            external_id = match.group(1)
            city_node = card.select_one(
                '[data-qa="vacancy-serp__vacancy-address"], '
                '[data-qa*="vacancy-view-location"], [data-qa*="address"]'
            )
            time_node = card.find("time")
            parsed[external_id] = {
                "external_id": external_id,
                "url": urljoin(self.config.hh_base_url.rstrip("/") + "/", href),
                "title": title,
                "city": city_node.get_text(" ", strip=True) if city_node else None,
                "published_at": self._parse_datetime(
                    time_node.get("datetime") if time_node else None
                ),
                "work_format": self._work_format(card.get_text(" ", strip=True)),
                "schedule": self._schedule(card.get_text(" ", strip=True)),
            }
        return list(parsed.values())

    @staticmethod
    def _cards_from_title_links(soup: BeautifulSoup) -> list[Tag]:
        cards_by_id: dict[int, Tag] = {}
        for link in soup.select('a[href*="/vacancy/"]'):
            if not link.get_text(" ", strip=True):
                continue
            parent = link
            for _ in range(8):
                if parent.parent is None:
                    break
                parent = parent.parent
                if not isinstance(parent, Tag):
                    break
                if parent.name in {"article", "li"} or parent.has_attr("data-qa"):
                    cards_by_id[id(parent)] = parent
                    break
        return list(cards_by_id.values())

    @staticmethod
    def _is_empty_results(html: str) -> bool:
        text = BeautifulSoup(html, "html.parser").get_text(" ", strip=True).casefold()
        return any(
            marker in text
            for marker in (
                "ничего не найдено",
                "вакансий не найдено",
                "нет подходящих вакансий",
            )
        )

    async def _fetch_details(self, item: dict[str, Any]) -> Vacancy:
        html = await self._get_html(item["url"])
        soup = BeautifulSoup(html, "html.parser")
        description = soup.select_one('[data-qa="vacancy-description"]')
        if description is None:
            description = soup.select_one(".vacancy-description")
        responsibilities = (
            description.get_text("\n", strip=True) if description is not None else ""
        )
        if not responsibilities:
            raise ValueError(
                "hh.ru vacancy detail page does not contain responsibilities"
            )

        title_node = soup.select_one('h1[data-qa="vacancy-title"]')
        city_node = soup.select_one(
            '[data-qa="vacancy-view-location"], ' '[data-qa*="vacancy-view-location"]'
        )
        schedule_node = soup.select_one(
            '[data-qa="vacancy-view-employment-mode"], '
            '[data-qa="vacancy-view-schedule"]'
        )
        work_text = " ".join(
            node.get_text(" ", strip=True)
            for node in soup.select(
                '[data-qa*="vacancy-view-work-location"], '
                '[data-qa*="vacancy-view-work-format"], '
                '[data-qa*="vacancy-view-employment-mode"]'
            )
        )
        enriched = {
            **item,
            "title": (
                title_node.get_text(" ", strip=True) if title_node else item["title"]
            ),
            "city": city_node.get_text(" ", strip=True) if city_node else item["city"],
            "work_format": self._work_format(work_text) or item["work_format"],
            "schedule": (
                schedule_node.get_text(" ", strip=True)
                if schedule_node is not None
                else item["schedule"]
            ),
        }
        return self._to_vacancy(enriched, responsibilities)

    def _to_vacancy(self, item: dict[str, Any], responsibilities: str) -> Vacancy:
        external_id = str(item["external_id"])
        return Vacancy(
            vacancyId=f"hh:{external_id}",
            source=PlatformSource.HH,
            externalId=external_id,
            url=item["url"],
            title=item["title"],
            responsibilities=responsibilities,
            publishedAt=item["published_at"],
            city=item["city"],
            workFormat=item["work_format"],
            schedule=item["schedule"],
        )

    @staticmethod
    def _parse_datetime(value: Any) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    @staticmethod
    def _work_format(value: str) -> str | None:
        normalized = value.casefold().replace("ё", "е")
        if "гибрид" in normalized or "hybrid" in normalized:
            return "hybrid"
        if "удален" in normalized or "remote" in normalized:
            return "remote"
        if "офис" in normalized or "на месте" in normalized:
            return "office"
        return None

    @staticmethod
    def _schedule(value: str) -> str | None:
        normalized = value.casefold().replace("ё", "е")
        markers = (
            "полный день",
            "частичная занятость",
            "сменный график",
            "гибкий график",
        )
        return next((marker for marker in markers if marker in normalized), None)
