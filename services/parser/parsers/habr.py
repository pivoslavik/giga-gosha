from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from bs4 import BeautifulSoup

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy
from .base import Listing, VacancyParser, job_posting, parse_datetime, schedule_code

logger = logging.getLogger(__name__)


class HabrParser(VacancyParser):
    """Use the frontend API for search and public cards for the full text."""

    source = PlatformSource.HABR

    async def _pages(
        self, published_from: datetime, page_size: int, max_pages: int
    ) -> AsyncIterator[list[Listing]]:
        for page in range(1, max_pages + 1):
            payload = await self._get_json(
                self.config.habr_api_url,
                params={"page": page, "per_page": min(page_size, 50)},
            )
            listings = self._extract_items(payload)
            meta = payload.get("meta") or {} if isinstance(payload, dict) else {}
            if not listings:
                if meta.get("totalResults") and page <= meta.get("totalPages", 0):
                    raise RuntimeError("Habr returned an unexpected empty page")
                return
            items = []
            for row in listings:
                item = self._normalize_listing_item(row, self.config.habr_base_url)
                if item is not None:
                    items.append(item)
                else:
                    logger.warning("Skipping malformed Habr listing")
            if not items:
                raise RuntimeError(
                    "Habr Career API page contained no recognizable vacancy records"
                )
            if all(
                item["published_at"] and item["published_at"] < published_from
                for item in items
            ):
                return
            yield items
            if meta.get("totalPages") and page >= meta["totalPages"]:
                return
        raise RuntimeError("Habr page limit reached before end of search")

    async def _get_json(self, url: str, *, params: dict[str, Any]) -> Any:
        async with self._request_semaphore:
            async with self.session.get(
                url,
                params=params,
                headers={
                    "User-Agent": self.config.http_user_agent,
                    "Accept": "application/json",
                },
            ) as response:
                response.raise_for_status()
                return await response.json(content_type=None)

    @classmethod
    def _extract_items(cls, payload: Any) -> list[dict[str, Any]]:
        """Handle the nested list envelopes used by the Habr frontend API."""
        if isinstance(payload, list):
            items = [item for item in payload if isinstance(item, dict)]
            if payload and not items:
                raise RuntimeError(
                    "Habr API page contained no recognizable vacancy records"
                )
            return items
        if not isinstance(payload, dict):
            raise RuntimeError("Habr Career API returned a non-object response")

        for key in ("vacancies", "items", "list", "results", "data"):
            if key not in payload:
                continue
            value = payload[key]
            if isinstance(value, (list, dict)):
                return cls._extract_items(value)
        raise RuntimeError("Habr Career API response has no vacancy-list field")

    @classmethod
    def _normalize_listing_item(
        cls, item: dict[str, Any], base_url: str
    ) -> dict[str, Any] | None:
        external_id = cls._first_value(
            item, "id", "vacancy_id", "vacancyId", "external_id"
        )
        title = cls._first_value(item, "title", "name", "position")
        if external_id is None or not title:
            return None
        external_id = str(external_id)

        if not external_id.isascii() or not external_id.isdecimal():
            return None
        url = f"{base_url.rstrip('/')}/vacancies/{external_id}"
        date = item.get("publishedDate")
        published_at = parse_datetime(
            date.get("date") if isinstance(date, dict) else date
        )
        if published_at is None:
            published_at = parse_datetime(
                cls._first_value(
                    item, "published_at", "publishedAt", "date", "date_published"
                )
            )
        responsibilities = cls._html_to_text(
            str(cls._first_value(item, "description", "responsibilities") or "")
        )
        return {
            "external_id": external_id,
            "url": url,
            "title": str(title).strip(),
            "responsibilities": responsibilities,
            "published_at": published_at,
            "city": cls._extract_city(item),
            "work_format": cls._work_format(item),
            "schedule": schedule_code(cls._as_text(item.get("schedule"))),
            "changed_at": parse_datetime(item.get("updatedAt")),
        }

    async def _fetch_details(self, item: dict[str, Any]) -> Vacancy:
        html = await self._get_html(item["url"])
        soup = BeautifulSoup(html, "html.parser")
        structured = job_posting(soup)
        description = self._description(soup, structured)
        if not description:
            description = item["responsibilities"]
        if not description:
            raise ValueError(
                "Habr vacancy detail page does not contain responsibilities"
            )

        return Vacancy(
            vacancyId=f"habr:{item['external_id']}",
            source=self.source,
            externalId=item["external_id"],
            url=item["url"],
            title=structured.get("title") or item["title"],
            responsibilities=description,
            publishedAt=item["published_at"]
            or parse_datetime(structured.get("datePosted")),
            city=item["city"] or self._structured_city(structured),
            workFormat=item["work_format"] or self._work_format(structured),
            schedule=item["schedule"],
        )

    @staticmethod
    def _description(soup: BeautifulSoup, structured: dict[str, Any]) -> str:
        value = structured.get("description")
        if value:
            return HabrParser._html_to_text(str(value))
        node = soup.select_one(
            '[data-qa="vacancy-description"], .vacancy-description__text, .vacancy-description, .job-description'
        )
        return node.get_text("\n", strip=True) if node else ""

    @staticmethod
    def _structured_city(structured: dict[str, Any]) -> str | None:
        locations = structured.get("jobLocation") or []
        if isinstance(locations, dict):
            locations = [locations]
        if not isinstance(locations, list):
            return None
        for location in locations:
            if not isinstance(location, dict):
                continue
            address = location.get("address") or {}
            if isinstance(address, dict):
                city = address.get("addressLocality")
                if city:
                    return str(city)
        return None

    @classmethod
    def _extract_city(cls, item: dict[str, Any]) -> str | None:
        for key in ("locations", "location", "city", "place"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if isinstance(value, dict):
                city = cls._first_value(value, "title", "name", "city")
                if city:
                    return str(city)
            if isinstance(value, list):
                names = []
                for location in value:
                    if isinstance(location, dict):
                        name = cls._first_value(location, "title", "name", "city")
                        if name:
                            names.append(str(name))
                    elif location:
                        names.append(str(location))
                if names:
                    return ", ".join(dict.fromkeys(names))
        return None

    @staticmethod
    def _work_format(item: dict[str, Any]) -> str | None:
        # Never infer remote work from free text ("удалёнка невозможна").
        values = (
            " ".join(
                str(item.get(key) or "")
                for key in ("work_format", "workFormat", "jobLocationType")
            )
            .casefold()
            .replace("ё", "е")
        )
        if "гибрид" in values or "hybrid" in values:
            return "hybrid"
        if any(word in values for word in ("офис", "office", "onsite", "on_site")):
            return "office"
        if any(word in values for word in ("удален", "remote", "telecommute")):
            return "remote"
        if item.get("remote") is True or item.get("remoteWork") is True:
            return "remote"
        return None

    @staticmethod
    def _first_value(item: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            value = item.get(key)
            if value not in (None, ""):
                return value
        return None

    @staticmethod
    def _html_to_text(value: str) -> str:
        return BeautifulSoup(value, "html.parser").get_text("\n", strip=True)

    @classmethod
    def _as_text(cls, value: Any) -> str | None:
        if isinstance(value, str):
            return value.strip() or None
        if isinstance(value, dict):
            label = cls._first_value(value, "title", "name", "label", "value")
            return str(label).strip() if label is not None else None
        if isinstance(value, list):
            items = [cls._as_text(item) for item in value]
            return ", ".join(item for item in items if item) or None
        return str(value) if value is not None else None
