import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse

from aiohttp import ClientError, ClientSession
from bs4 import BeautifulSoup, Tag

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy

logger = logging.getLogger(__name__)
VACANCY_PATH = re.compile(r"^/vacancies/(\d+)(?:/|$)")


class HabrProvider:
    def __init__(
        self,
        session: ClientSession,
        base_url: str = "https://career.habr.com",
        fetch_details: bool = True,
    ) -> None:
        self.session = session
        self.base_url = base_url.rstrip("/")
        self.fetch_details = fetch_details
        self._detail_semaphore = asyncio.Semaphore(4)

    async def search(
        self,
        query: str,
        published_from: datetime,
        per_page: int,
        max_pages: int,
        known_ids: set[str] | None = None,
    ) -> AsyncIterator[Vacancy]:
        known_ids = known_ids if known_ids is not None else set()
        for page in range(1, max_pages + 1):
            params = {"q": query, "page": page}
            async with self.session.get(
                f"{self.base_url}/vacancies",
                params=params,
                headers={
                    "User-Agent": "GigaGosha/1.0 (educational vacancy parser)"
                },
            ) as response:
                response.raise_for_status()
                html = await response.text()
            if self._is_block_page(html):
                raise RuntimeError(
                    "Habr Career returned an anti-bot or access-check page"
                )
            items = self._parse_page(html)
            if not items:
                break
            found_on_page = 0
            for item in items:
                if item.vacancy_id in known_ids:
                    continue
                known_ids.add(item.vacancy_id)
                if item.published_at and item.published_at < published_from:
                    continue
                if self.fetch_details:
                    item = await self._with_details(item)
                found_on_page += 1
                yield item
            if found_on_page == 0 and all(
                item.published_at and item.published_at < published_from
                for item in items
            ):
                break

    def _parse_page(self, html: str) -> list[Vacancy]:
        soup = BeautifulSoup(html, "html.parser")
        vacancies: dict[str, Vacancy] = {}
        for anchor in soup.find_all("a", href=True):
            href = str(anchor.get("href", ""))
            match = VACANCY_PATH.match(urlparse(href).path)
            title = anchor.get_text(" ", strip=True)
            if not match or not title:
                continue
            vacancy_id = match.group(1)
            card = self._find_card(anchor)
            if card is None:
                card = anchor.parent or anchor
            text = card.get_text(" ", strip=True)
            company = self._extract_company(card)
            skills = [
                skill.get_text(" ", strip=True)
                for skill in card.select('a[href*="/skills/"]')
                if skill.get_text(" ", strip=True)
            ]
            time_element = card.find("time")
            published_at = self._parse_datetime(
                (time_element.get("datetime") or time_element.get_text(" ", strip=True))
                if time_element
                else None
            )
            vacancies[vacancy_id] = Vacancy(
                source=PlatformSource.HABR,
                vacancy_id=vacancy_id,
                title=title,
                url=urljoin(self.base_url, href),
                company=company,
                description=text[:50_000],
                location=self._extract_location(card),
                remote=self._is_remote(text),
                experience=self._extract_level(text),
                salary=self._extract_salary(text),
                skills=skills,
                published_at=published_at,
                raw={"card_text": text[:5000]},
            )
        return list(vacancies.values())

    async def _with_details(self, vacancy: Vacancy) -> Vacancy:
        async with self._detail_semaphore:
            try:
                async with self.session.get(
                    str(vacancy.url),
                    headers={
                        "User-Agent": "GigaGosha/1.0 (educational vacancy parser)"
                    },
                ) as response:
                    response.raise_for_status()
                    html = await response.text()
            except (ClientError, TimeoutError, ValueError) as error:
                logger.warning(
                    "Could not load Habr vacancy details %s: %s",
                    vacancy.vacancy_id,
                    error,
                )
                return vacancy

        if self._is_block_page(html):
            logger.warning(
                "Habr returned an access-check page for vacancy %s",
                vacancy.vacancy_id,
            )
            return vacancy

        soup = BeautifulSoup(html, "html.parser")
        structured = self._job_posting(soup)
        description = self._description(soup, structured) or vacancy.description
        company = vacancy.company
        organization = structured.get("hiringOrganization") or {}
        if isinstance(organization, list):
            organization = organization[0] if organization else {}
        if isinstance(organization, dict):
            company = organization.get("name") or company
        location = self._structured_location(structured) or vacancy.location
        employment = structured.get("employmentType") or vacancy.employment
        experience = structured.get("experienceRequirements") or vacancy.experience
        skills = (
            structured.get("skills")
            or structured.get("qualifications")
            or vacancy.skills
        )
        if isinstance(skills, str):
            skills = [
                item.strip()
                for item in re.split(r"[,;]", skills)
                if item.strip()
            ]
        if not isinstance(skills, list):
            skills = vacancy.skills
        skills = [
            str(item.get("name") or item.get("value") or "")
            if isinstance(item, dict)
            else str(item)
            for item in skills
        ]
        skills = [item for item in skills if item]
        date_posted = self._parse_datetime(structured.get("datePosted"))
        salary = self._structured_salary(structured) or vacancy.salary
        structured_remote = self._is_remote(
            " ".join((str(structured.get("jobLocationType", "")), description))
        )
        raw_fields = (
            "@type",
            "datePosted",
            "hiringOrganization",
            "jobLocation",
            "jobLocationType",
            "employmentType",
            "experienceRequirements",
            "skills",
            "qualifications",
            "baseSalary",
        )
        compact_job_posting = {
            key: structured[key]
            for key in raw_fields
            if structured.get(key) is not None
        }
        return vacancy.model_copy(
            update={
                "description": description[:50_000],
                "company": str(company)[:512] if company else None,
                "location": location,
                "remote": (
                    vacancy.remote
                    if structured_remote is None
                    else structured_remote
                ),
                "employment": self._structured_value(employment),
                "experience": self._structured_value(experience),
                "skills": skills,
                "salary": salary,
                "published_at": date_posted or vacancy.published_at,
                "raw": {**vacancy.raw, "job_posting": compact_job_posting},
            }
        )

    @staticmethod
    def _job_posting(soup: BeautifulSoup) -> dict:
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                data = json.loads(script.string or script.get_text())
            except (json.JSONDecodeError, TypeError):
                continue
            candidates = list(data) if isinstance(data, list) else [data]
            while candidates:
                candidate = candidates.pop(0)
                if not isinstance(candidate, dict):
                    continue
                graph = candidate.get("@graph", [])
                if isinstance(graph, list):
                    candidates.extend(graph)
                kind = candidate.get("@type", [])
                if isinstance(kind, str):
                    kind = [kind]
                if any(
                    str(value).rstrip("/").rsplit("/", 1)[-1].lower()
                    == "jobposting"
                    for value in kind
                ):
                    return candidate
        return {}

    @staticmethod
    def _description(soup: BeautifulSoup, structured: dict) -> str | None:
        value = structured.get("description")
        if value:
            return BeautifulSoup(str(value), "html.parser").get_text(" ", strip=True)
        for selector in (
            'meta[property="og:description"]',
            'meta[name="description"]',
            '[class*="vacancy-description"]',
            '[class*="description"]',
        ):
            element = soup.select_one(selector)
            if element:
                value = element.get("content") or element.get_text(" ", strip=True)
                if value:
                    return str(value).strip()
        return None

    @staticmethod
    def _structured_location(structured: dict) -> str | None:
        locations = structured.get("jobLocation") or []
        if isinstance(locations, dict):
            locations = [locations]
        for location in locations:
            if not isinstance(location, dict):
                continue
            address = location.get("address") or {}
            if isinstance(address, str) and address.strip():
                return address.strip()[:512]
            if isinstance(address, dict):
                value = address.get("addressLocality") or address.get("addressRegion")
                if value:
                    return str(value)[:512]
        return None

    @staticmethod
    def _structured_value(value: object) -> str | None:
        if not value:
            return None
        if isinstance(value, list):
            items = [HabrProvider._structured_value(item) for item in value]
            return ", ".join(item for item in items if item) or None
        if isinstance(value, dict):
            for key in ("name", "value", "description"):
                if value.get(key):
                    return str(value[key])[:512]
            months = value.get("monthsOfExperience")
            if months is not None:
                return f"{months} мес."
            return None
        return str(value)[:512]

    @staticmethod
    def _structured_salary(structured: dict) -> dict[str, str] | None:
        salary = structured.get("baseSalary")
        if not isinstance(salary, dict):
            return None
        value = salary.get("value")
        if not isinstance(value, dict):
            return None
        minimum = value.get("minValue")
        maximum = value.get("maxValue")
        if minimum is not None and maximum is not None:
            amount = f"{minimum}–{maximum}"
        elif minimum is not None or maximum is not None:
            amount = str(minimum if minimum is not None else maximum)
        else:
            return None
        currency = value.get("currency") or salary.get("currency")
        unit = value.get("unitText")
        parts = [amount]
        if currency:
            parts.append(str(currency))
        if unit:
            parts.append(str(unit))
        return {"text": " ".join(parts)}

    @staticmethod
    def _find_card(anchor: Tag) -> Tag | None:
        for parent in anchor.parents:
            if not isinstance(parent, Tag):
                continue
            classes = " ".join(parent.get("class", [])).lower()
            if parent.name in {"article", "li"} or "vacancy" in classes:
                return parent
            if len(parent.get_text(" ", strip=True)) > 5000:
                break
        return None

    @staticmethod
    def _extract_company(card: Tag) -> str | None:
        for link in card.select('a[href*="/companies/"]'):
            name = link.get_text(" ", strip=True)
            if name:
                return name
        for candidate in card.find_all(["span", "div", "p"]):
            classes = " ".join(candidate.get("class", [])).lower()
            text = candidate.get_text(" ", strip=True)
            if text and ("company" in classes or "employer" in classes):
                return text[:512]
        return None

    @staticmethod
    def _extract_location(card: Tag) -> str | None:
        selectors = (
            '[class*="location"]',
            '[data-qa*="location"]',
        )
        for selector in selectors:
            for element in card.select(selector):
                value = element.get_text(" ", strip=True)
                if value and not re.search(r"удал[её]н", value, re.I):
                    return value[:512]
        return None

    @staticmethod
    def _is_remote(text: str) -> bool | None:
        if re.search(r"удал[её]н|remote|telecommute", text, re.I):
            return True
        if re.search(r"только офис|офисный формат", text, re.I):
            return False
        return None

    @staticmethod
    def _extract_level(text: str) -> str | None:
        match = re.search(r"\b(Intern|Junior|Middle|Senior|Lead)\b", text, re.I)
        return match.group(1) if match else None

    @staticmethod
    def _extract_salary(text: str) -> dict[str, str] | None:
        match = re.search(
            r"(?:от|до)?\s?[\d\s]{2,}(?:\s*[-–—]\s*[\d\s]+)?"
            r"\s?(?:₽|руб\.?|USD|EUR|€|\$)",
            text,
            re.I,
        )
        return {"text": match.group(0).strip()} if match else None

    @staticmethod
    def _parse_datetime(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except ValueError:
            pass
        try:
            parsed = parsedate_to_datetime(value)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            pass
        months = {
            "января": 1,
            "февраля": 2,
            "марта": 3,
            "апреля": 4,
            "мая": 5,
            "июня": 6,
            "июля": 7,
            "августа": 8,
            "сентября": 9,
            "октября": 10,
            "ноября": 11,
            "декабря": 12,
        }
        lowered = value.lower()
        now = datetime.now(timezone.utc)
        if "сегодня" in lowered:
            return now.replace(hour=0, minute=0, second=0, microsecond=0)
        if "вчера" in lowered:
            return (now - timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
        match = re.search(r"(\d{1,2})\s+([а-яё]+)(?:\s+(\d{4}))?", lowered)
        if not match or match.group(2) not in months:
            return None
        year = int(match.group(3)) if match.group(3) else now.year
        try:
            parsed = datetime(
                year,
                months[match.group(2)],
                int(match.group(1)),
                tzinfo=timezone.utc,
            )
        except ValueError:
            return None
        if not match.group(3) and parsed > now + timedelta(days=1):
            parsed = parsed.replace(year=year - 1)
        return parsed

    @staticmethod
    def _is_block_page(html: str) -> bool:
        return bool(
            re.search(
                r"captcha|cloudflare|доступ ограничен|вы не робот|"
                r"verify you are human|robot check",
                html,
                re.I,
            )
        )
