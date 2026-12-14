import asyncio
from datetime import datetime, timezone

import pytest
from bs4 import BeautifulSoup
from pydantic import ValidationError

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy
from services.parser.providers.habr import HabrProvider
from services.parser.providers.hh import HHProvider


def test_hh_search_item_is_normalized_to_shared_vacancy_contract():
    vacancy = HHProvider._from_search_item(
        {
            "id": "12345",
            "name": "Python-разработчик",
            "alternate_url": "https://hh.ru/vacancy/12345",
            "published_at": "2026-12-12T10:00:00+0300",
            "area": {"name": "Сургут"},
            "employer": {"name": "Пример"},
            "experience": {"name": "Нет опыта"},
            "employment": {"name": "Полная занятость"},
            "schedule": {"name": "Полный день"},
            "salary": {"from": 80000, "to": 120000, "currency": "RUR"},
            "snippet": {
                "requirement": "Python, SQL",
                "responsibility": "Разработка API",
            },
            "professional_roles": [{"name": "Программист, разработчик"}],
        }
    )

    assert vacancy.source is PlatformSource.HH
    assert vacancy.vacancy_id == "12345"
    assert vacancy.title == "Python-разработчик"
    assert vacancy.company == "Пример"
    assert "Разработка API" in vacancy.description
    assert vacancy.location == "Сургут"
    assert vacancy.skills == ["Программист, разработчик"]


def test_hh_search_skips_known_ids_before_loading_details():
    payload = {
        "pages": 1,
        "items": [
            {
                "id": "12345",
                "name": "Already stored",
                "alternate_url": "https://hh.ru/vacancy/12345",
            },
            {
                "id": "67890",
                "name": "New vacancy",
                "alternate_url": "https://hh.ru/vacancy/67890",
            },
        ],
    }

    class FakeResponse:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def raise_for_status(self):
            return None

        async def json(self):
            return payload

    class FakeSession:
        def get(self, *_args, **_kwargs):
            return FakeResponse()

    provider = HHProvider(session=FakeSession(), fetch_details=False)
    known_ids = {"12345"}

    async def collect():
        return [
            vacancy
            async for vacancy in provider.search(
                "Python",
                datetime(2026, 12, 1, tzinfo=timezone.utc),
                per_page=50,
                max_pages=1,
                known_ids=known_ids,
            )
        ]

    vacancies = asyncio.run(collect())

    assert [vacancy.vacancy_id for vacancy in vacancies] == ["67890"]
    assert known_ids == {"12345", "67890"}


def test_habr_html_page_yields_only_vacancy_cards():
    html = """
    <html><body>
      <article class="vacancy-card">
        <time datetime="2026-12-12T10:00:00+03:00">12 декабря</time>
        <a href="/companies/example">Example LLC</a>
        <a href="/vacancies/987654">Python Developer</a>
        <a href="/skills/python">Python</a>
        <span>Junior</span><span>Можно удалённо</span>
      </article>
      <a href="/vacancies/skills/python">Python vacancies</a>
      <a href="/companies/example">Example LLC</a>
    </body></html>
    """
    provider = HabrProvider(session=None)  # parsing does not perform I/O

    vacancies = provider._parse_page(html)

    assert len(vacancies) == 1
    vacancy = vacancies[0]
    assert vacancy.source is PlatformSource.HABR
    assert vacancy.vacancy_id == "987654"
    assert vacancy.title == "Python Developer"
    assert vacancy.company == "Example LLC"
    assert vacancy.skills == ["Python"]
    assert vacancy.experience == "Junior"
    assert vacancy.published_at == datetime(2026, 12, 12, 7, 0, tzinfo=timezone.utc)


def test_vacancy_rejects_missing_required_url():
    with pytest.raises(ValidationError):
        Vacancy(source=PlatformSource.HH, vacancy_id="1", title="Title")


def test_habr_jobposting_details_are_normalized():
    html = """
    <html><head>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Python Engineer",
        "description": "<p>Build APIs</p>",
        "datePosted": "2026-12-12T10:00:00+03:00",
        "hiringOrganization": {"name": "Example"},
        "employmentType": ["FULL_TIME", "CONTRACTOR"],
        "skills": "Python, SQL"
      }
      </script>
    </head><body></body></html>
    """
    provider = HabrProvider(session=None)
    soup = BeautifulSoup(html, "html.parser")
    structured = provider._job_posting(soup)
    assert structured["title"] == "Python Engineer"
    assert provider._description(soup, structured) == "Build APIs"
    assert provider._parse_datetime(structured["datePosted"]) == datetime(
        2026, 12, 12, 7, 0, tzinfo=timezone.utc
    )


def test_habr_enriches_vacancy_from_jobposting_jsonld():
    html = """
    <html><head>
      <script type="application/ld+json">
      {
        "@context": "https://schema.org",
        "@type": "https://schema.org/JobPosting",
        "description": "<p>Build APIs</p>",
        "datePosted": "2026-12-12T10:00:00+03:00",
        "hiringOrganization": {"name": "Example"},
        "jobLocationType": "TELECOMMUTE",
        "employmentType": ["FULL_TIME", "CONTRACTOR"],
        "experienceRequirements": {"monthsOfExperience": 6},
        "skills": "Python, SQL",
        "baseSalary": {
          "currency": "RUB",
          "value": {"minValue": 100000, "maxValue": 150000, "unitText": "MONTH"}
        }
      }
      </script>
    </head><body></body></html>
    """

    class FakeResponse:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        def raise_for_status(self):
            return None

        async def text(self):
            return html

    class FakeSession:
        def get(self, *_args, **_kwargs):
            return FakeResponse()

    vacancy = Vacancy(
        source=PlatformSource.HABR,
        vacancy_id="987654",
        title="Python Developer",
        url="https://career.habr.com/vacancies/987654",
    )
    provider = HabrProvider(session=FakeSession())
    enriched = asyncio.run(provider._with_details(vacancy))

    assert enriched.company == "Example"
    assert enriched.description == "Build APIs"
    assert enriched.remote is True
    assert enriched.employment == "FULL_TIME, CONTRACTOR"
    assert enriched.experience == "6 мес."
    assert enriched.skills == ["Python", "SQL"]
    assert enriched.salary == {"text": "100000–150000 RUB MONTH"}
    assert enriched.published_at == datetime(
        2026, 12, 12, 7, 0, tzinfo=timezone.utc
    )
