import asyncio
import logging
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any
from urllib.parse import urljoin

from aiohttp import ClientError, ClientSession
from bs4 import BeautifulSoup
from pydantic import ValidationError

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy

logger = logging.getLogger(__name__)


class HHProvider:
    def __init__(
        self,
        session: ClientSession,
        base_url: str = "https://api.hh.ru",
        user_agent: str = "GigaGosha/1.0 (vacancy parser)",
        fetch_details: bool = True,
    ) -> None:
        self.session = session
        self.base_url = base_url.rstrip("/")
        self.headers = {"HH-User-Agent": user_agent, "User-Agent": user_agent}
        self.fetch_details = fetch_details
        self._detail_semaphore = asyncio.Semaphore(5)

    async def search(
        self,
        query: str,
        published_from: datetime,
        per_page: int,
        max_pages: int,
        known_ids: set[str] | None = None,
    ) -> AsyncIterator[Vacancy]:
        known_ids = known_ids if known_ids is not None else set()
        seen_ids: set[str] = set()
        date_from = published_from.isoformat(timespec="seconds")
        for page in range(max_pages):
            params = {
                "text": query,
                "date_from": date_from,
                "page": page,
                "per_page": min(per_page, 100),
                "order_by": "publication_time",
            }
            async with self.session.get(
                f"{self.base_url}/vacancies", params=params, headers=self.headers
            ) as response:
                response.raise_for_status()
                payload = await response.json()

            if payload.get("errors"):
                raise RuntimeError(f"hh.ru API returned errors: {payload['errors']}")
            items = payload.get("items") or []
            if not items:
                break

            for item in items:
                vacancy_id = str(item.get("id", ""))
                if (
                    not vacancy_id
                    or vacancy_id in known_ids
                    or vacancy_id in seen_ids
                ):
                    continue
                seen_ids.add(vacancy_id)
                try:
                    vacancy = self._from_search_item(item)
                except (KeyError, TypeError, ValueError, ValidationError):
                    logger.warning(
                        "Skipping malformed hh vacancy %s", vacancy_id, exc_info=True
                    )
                    continue
                known_ids.add(vacancy_id)
                if self.fetch_details:
                    vacancy = await self._with_details(vacancy)
                yield vacancy

            pages = int(payload.get("pages") or page + 1)
            if page + 1 >= pages:
                break

    @staticmethod
    def _from_search_item(item: dict[str, Any]) -> Vacancy:
        snippet = item.get("snippet") or {}
        description = "\n".join(
            value.strip()
            for value in (snippet.get("requirement"), snippet.get("responsibility"))
            if value
        )
        salary = item.get("salary")
        area = item.get("area") or {}
        employer = item.get("employer") or {}
        schedule = item.get("schedule") or {}
        employment = item.get("employment") or {}
        experience = item.get("experience") or {}
        return Vacancy(
            source=PlatformSource.HH,
            vacancy_id=str(item["id"]),
            title=item.get("name") or "Без названия",
            url=item.get("alternate_url")
            or urljoin("https://hh.ru", f"/vacancy/{item['id']}"),
            company=employer.get("name"),
            description=description[:50_000],
            location=area.get("name"),
            salary=salary,
            experience=experience.get("name"),
            employment=employment.get("name"),
            schedule=schedule.get("name"),
            remote=(
                "удал" in (schedule.get("name") or "").lower()
                or schedule.get("id") == "remote"
            ),
            skills=[
                role.get("name", "")
                for role in item.get("professional_roles") or []
                if role.get("name")
            ],
            published_at=item.get("published_at"),
            raw={
                "snippet": snippet,
                "professional_roles": item.get("professional_roles") or [],
            },
        )

    async def _with_details(self, vacancy: Vacancy) -> Vacancy:
        async with self._detail_semaphore:
            try:
                async with self.session.get(
                    f"{self.base_url}/vacancies/{vacancy.vacancy_id}",
                    headers=self.headers,
                ) as response:
                    response.raise_for_status()
                    detail = await response.json()
            except (ClientError, TimeoutError, ValueError) as error:
                logger.warning(
                    "Could not load hh vacancy details %s: %s",
                    vacancy.vacancy_id,
                    error,
                )
                return vacancy

        work_formats = detail.get("work_format") or []
        remote = any(
            "удал" in str(item.get("name", "")).lower()
            or "remote" in str(item.get("id", "")).lower()
            for item in work_formats
        )
        description = BeautifulSoup(
            detail.get("description") or "", "html.parser"
        ).get_text(" ", strip=True)
        detail_fields = (
            "work_format",
            "key_skills",
            "professional_roles",
            "employment",
            "schedule",
            "experience",
        )
        compact_detail = {
            key: detail[key] for key in detail_fields if detail.get(key) is not None
        }
        return vacancy.model_copy(
            update={
                "description": (description or vacancy.description)[:50_000],
                "skills": [
                    item.get("name", "")
                    for item in detail.get("key_skills") or []
                    if item.get("name")
                ]
                or vacancy.skills,
                "remote": remote or vacancy.remote,
                "raw": {**vacancy.raw, "detail": compact_detail},
            }
        )
