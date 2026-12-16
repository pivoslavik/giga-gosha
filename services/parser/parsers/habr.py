from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin

from aiohttp import ClientSession
from bs4 import BeautifulSoup

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy
from services.parser.config import ParserConfig

logger = logging.getLogger(__name__)


class HabrParser:
    """Habr Career adapter backed by /api/frontend/vacancies."""

    source = PlatformSource.HABR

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
        seen_external_ids: set[str] = set()
        for page in range(1, max_pages + 1):
            payload = await self._get_json(
                self.config.habr_api_url,
                params={
                    "page": page,
                    "per_page": min(page_size, 50),
                },
            )
            listings = self._extract_items(payload)
            if not listings:
                break

            in_window: list[dict[str, Any]] = []
            page_items: list[dict[str, Any]] = []
            old_items = 0
            normalized_items = 0
            for listing in listings:
                item = self._normalize_listing_item(listing, self.config.habr_base_url)
                if item is None:
                    logger.warning("Skipping Habr API item without id or title")
                    continue
                normalized_items += 1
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

            # A non-empty response with no valid vacancy records is not an
            # empty page. Treat it as an upstream schema change so the source
            # checkpoint is not advanced and the vacancies are not silently
            # missed. A page containing only IDs already seen on earlier
            # pages is different: keep pagination moving, bounded by max_pages.
            if normalized_items == 0:
                raise RuntimeError(
                    "Habr Career API page contained no recognizable vacancy records"
                )

            if not in_window:
                if page_items and old_items == len(page_items):
                    break
                continue

            results = await asyncio.gather(
                *(self._fetch_details(item) for item in in_window),
                return_exceptions=True,
            )
            for item, result in zip(in_window, results, strict=True):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                if isinstance(result, Exception):
                    logger.warning(
                        "Skipping Habr vacancy %s because its detail page failed: %s",
                        item["external_id"],
                        result,
                    )
                    continue
                yield result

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

    async def _get_html(self, url: str) -> str:
        async with self._request_semaphore:
            async with self.session.get(
                url,
                headers={"User-Agent": self.config.http_user_agent},
            ) as response:
                response.raise_for_status()
                html = await response.text()

        lowered = html.casefold()
        if "проверка браузера" in lowered or (
            "captcha" in lowered and "jobposting" not in lowered
        ):
            raise RuntimeError("Habr Career returned an access-check page")
        return html

    @classmethod
    def _extract_items(cls, payload: Any) -> list[dict[str, Any]]:
        """Handle the nested list envelopes used by the Habr frontend API."""
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if not isinstance(payload, dict):
            raise RuntimeError("Habr Career API returned a non-object response")

        for key in ("vacancies", "items", "list", "results", "data"):
            if key not in payload:
                continue
            value = payload[key]
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
            if isinstance(value, dict):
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

        raw_url = cls._first_value(item, "url", "public_url", "href")
        if raw_url:
            url = urljoin(f"{base_url.rstrip('/')}/", str(raw_url))
        else:
            slug = cls._first_value(item, "slug")
            path = f"/vacancies/{slug}" if slug else f"/vacancies/{external_id}"
            url = urljoin(f"{base_url.rstrip('/')}/", path.lstrip("/"))

        published_value = cls._first_value(
            item, "published_at", "publishedAt", "date", "date_published"
        )
        published_date = item.get("publishedDate")
        if published_value is None and isinstance(published_date, dict):
            published_value = published_date.get("date")
        published_at = cls._parse_datetime(published_value)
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
            "schedule": cls._as_text(
                cls._first_value(item, "schedule", "employment", "employment_type")
            ),
        }

    async def _fetch_details(self, item: dict[str, Any]) -> Vacancy:
        html = await self._get_html(item["url"])
        soup = BeautifulSoup(html, "html.parser")
        structured = self._job_posting(soup)
        description = self._description(soup, structured)
        if not description:
            description = item["responsibilities"]
        if not description:
            raise ValueError(
                "Habr vacancy detail page does not contain responsibilities"
            )

        title = structured.get("title") or item["title"]
        city = self._structured_city(structured) or item["city"]
        published_at = (
            self._parse_datetime(structured.get("datePosted")) or item["published_at"]
        )
        location_type = str(structured.get("jobLocationType") or "")
        work_format = self._work_format(
            {
                "work_format": item["work_format"],
                "remote": item.get("remote") or location_type,
                "description": description,
            }
        )
        schedule = self._as_text(structured.get("employmentType")) or item["schedule"]
        enriched = {
            **item,
            "title": title,
            "city": city,
            "published_at": published_at,
            "work_format": work_format,
            "schedule": schedule,
        }
        return self._to_vacancy(enriched, description)

    @staticmethod
    def _job_posting(soup: BeautifulSoup) -> dict[str, Any]:
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                data = json.loads(script.string or script.get_text())
            except (TypeError, json.JSONDecodeError):
                continue
            candidates = data if isinstance(data, list) else [data]
            expanded: list[dict[str, Any]] = []
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                graph = candidate.get("@graph")
                if isinstance(graph, list):
                    expanded.extend(value for value in graph if isinstance(value, dict))
                expanded.append(candidate)
            for candidate in expanded:
                kind = candidate.get("@type")
                types = kind if isinstance(kind, list) else [kind]
                if any(
                    isinstance(value, str)
                    and value.rsplit("/", 1)[-1].rsplit("#", 1)[-1] == "JobPosting"
                    for value in types
                ):
                    return candidate
        return {}

    @staticmethod
    def _description(soup: BeautifulSoup, structured: dict[str, Any]) -> str:
        value = structured.get("description")
        if value:
            return HabrParser._html_to_text(str(value))
        node = soup.select_one(
            '[data-qa="vacancy-description"], .vacancy-description, .job-description'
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
        remote = item.get("remote")
        remote_work = item.get("remoteWork")
        values = " ".join(
            str(item.get(key) or "")
            for key in (
                "work_format",
                "workFormat",
                "remote",
                "remoteWork",
                "description",
                "jobLocationType",
            )
        )
        values = f"{values} {HabrParser._as_text(item.get('locations')) or ''}"
        values = values.casefold().replace("ё", "е")
        if "гибрид" in values or "hybrid" in values:
            return "hybrid"
        if remote is True or remote_work is True:
            return "remote"
        if "удален" in values or "remote" in values or "telecommute" in values:
            return "remote"
        if "офис" in values or "office" in values or "onsite" in values:
            return "office"
        return None

    def _to_vacancy(self, item: dict[str, Any], responsibilities: str) -> Vacancy:
        external_id = str(item["external_id"])
        return Vacancy(
            vacancyId=f"habr:{external_id}",
            source=PlatformSource.HABR,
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
    def _first_value(item: dict[str, Any], *keys: str) -> Any:
        for key in keys:
            value = item.get(key)
            if value not in (None, ""):
                return value
        return None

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
