import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, call
from urllib.parse import urlsplit
from uuid import uuid4

from bs4 import BeautifulSoup
from pydantic import ValidationError
import pytest

from packages.platforms import PlatformSource
from packages.vacancies import Vacancy, VacancyUpsertedEvent
from services.parser.config import ParserConfig
from services.parser.parsers import hh
from services.parser.parsers.base import SourceAccessError
from services.parser.parsers.habr import HabrParser
from services.parser.parsers.hh import HHParser
from services.parser.infrastructure.kafka import KafkaPublisher

NOW = datetime(2026, 12, 16, 0, 0, tzinfo=timezone.utc)


def make_config(**overrides):
    values = {
        "health_port": 8080,
        "interval_seconds": 600,
        "initial_lookback_days": 7,
        "request_timeout_seconds": 20,
        "max_pages": 3,
        "page_size": 100,
        "max_concurrent_requests": 3,
        "http_user_agent": "GigaGoshaTests/1.0 (educational project)",
        "hh_base_url": "https://hh.ru",
        "hh_search_url": "https://hh.ru/search/vacancy",
        "hh_request_interval_min_seconds": 0.001,
        "hh_request_interval_max_seconds": 0.002,
        "hh_professional_role_ids": [156, 160],
        "habr_api_url": "https://career.habr.com/api/frontend/vacancies",
        "habr_base_url": "https://career.habr.com",
        "event_type": "vacancy.upserted",
        "kafka_brokers": "localhost:9092",
        "kafka_topic": "vacancies.upserted.v1",
        "kafka_partitions": 1,
        "kafka_replication_factor": 1,
        "publish_idle_seconds": 1,
        "publish_batch_size": 50,
        "detail_refresh_seconds": 3600,
        "publish_error_retry_seconds": 60,
        "publish_lease_seconds": 120,
    }
    values.update(overrides)
    return ParserConfig(_env_file=None, **values)


class FakeResponse:
    def __init__(self, *, text=None, json_data=None, tracker=None):
        self._text = text
        self._json_data = json_data
        self._tracker = tracker

    async def __aenter__(self):
        if self._tracker is not None:
            self._tracker["active"] += 1
            self._tracker["max_active"] = max(
                self._tracker["max_active"], self._tracker["active"]
            )
        await asyncio.sleep(0.005)
        return self

    async def __aexit__(self, *_args):
        if self._tracker is not None:
            self._tracker["active"] -= 1

    def raise_for_status(self):
        return None

    async def text(self):
        await asyncio.sleep(0.005)
        return self._text or ""

    async def json(self, content_type=None):
        await asyncio.sleep(0.005)
        return self._json_data


class FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []
        self.tracker = {"active": 0, "max_active": 0}

    def get(self, url, *, params=None, headers=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        response = self.handler(url, params or {}, headers or {}, self.tracker)
        response.url = urlsplit(url)
        return response


def hh_listing_page(ids=("12345", "67890")):
    return "<html><body>" + "".join(f"""
        <div data-qa="vacancy-serp__vacancy">
          <a data-qa="serp-item__title" href="/vacancy/{vacancy_id}">Developer {vacancy_id}</a>
          <span data-qa="vacancy-serp__vacancy-address">Москва</span>
          <time datetime="2026-12-15T10:00:00+03:00"></time>
          <span>Гибрид</span>
        </div>
        """ for vacancy_id in ids) + "</body></html>"


def hh_detail_page(vacancy_id):
    return f"""
    <html><body>
      <h1 data-qa="vacancy-title">Developer {vacancy_id}</h1>
      <div data-qa="vacancy-description">Разрабатывать внутренние API</div>
      <div data-qa="vacancy-view-work-format">Гибрид</div>
      <div data-qa="vacancy-view-employment-mode">Полный день</div>
      <div data-qa="vacancy-view-location">Москва</div>
    </body></html>
    """


def test_hh_uses_html_role_filters_and_returns_prefixed_vacancies():
    def handler(url, params, _headers, tracker):
        if url.endswith("/search/vacancy"):
            if dict(params).get("page") == "0":
                return FakeResponse(text=hh_listing_page(), tracker=tracker)
            return FakeResponse(
                text="<html><body>Ничего не найдено</body></html>", tracker=tracker
            )
        vacancy_id = url.rsplit("/", 1)[-1]
        return FakeResponse(text=hh_detail_page(vacancy_id), tracker=tracker)

    session = FakeSession(handler)
    parser = HHParser(session, make_config())

    async def collect():
        return [
            vacancy
            async for vacancy in parser.iter_vacancies(
                published_from=NOW - timedelta(days=7), page_size=100, max_pages=3
            )
        ]

    vacancies = asyncio.run(collect())

    assert [vacancy.vacancy_id for vacancy in vacancies] == [
        "hh:12345",
        "hh:67890",
    ]
    assert vacancies[0].source is PlatformSource.HH
    assert vacancies[0].responsibilities == "Разрабатывать внутренние API"
    assert vacancies[0].work_format == "hybrid"
    search_call = next(
        call for call in session.calls if "search/vacancy" in call["url"]
    )
    search_params = search_call["params"]
    assert not any(key == "text" for key, _value in search_params)
    assert [value for key, value in search_params if key == "search_field"] == [
        "name",
        "company_name",
        "description",
    ]
    assert [value for key, value in search_params if key == "professional_role"] == [
        "156",
        "160",
    ]
    assert session.tracker["max_active"] == 1


@pytest.mark.parametrize("low, high", [(2, 1), (0, 1), (1, float("inf"))])
def test_hh_rejects_invalid_request_intervals(low, high):
    with pytest.raises(ValidationError):
        make_config(
            hh_request_interval_min_seconds=low, hh_request_interval_max_seconds=high
        )


def test_hh_spaces_search_and_cards_without_holding_shared_slot(monkeypatch):
    starts = []
    now = 0.0
    shared = asyncio.Semaphore(1)

    def handler(url, params, headers, tracker):
        nonlocal now
        starts.append(now)
        now += 0.25
        html = hh_listing_page() if params else hh_detail_page(url.rsplit("/", 1)[-1])
        return FakeResponse(text=html)

    async def sleep(delay):
        nonlocal now
        assert not shared.locked()
        now += delay

    config = make_config(
        hh_request_interval_min_seconds=1, hh_request_interval_max_seconds=2
    )
    parser = HHParser(FakeSession(handler), config, shared)
    uniform = Mock(side_effect=[1.25, 1.75])
    monkeypatch.setattr(hh, "monotonic", lambda: now)
    monkeypatch.setattr(hh, "random", Mock(uniform=uniform))
    monkeypatch.setattr(hh, "asyncio", Mock(sleep=sleep))

    async def scan():
        return [v async for v in parser.iter_vacancies(NOW - timedelta(days=7), 100, 1)]

    assert len(asyncio.run(scan())) == 2
    assert uniform.call_args_list == [call(1, 2), call(1, 2)]
    assert starts == [0, 1.25, 3]


def test_hh_stops_on_inline_captcha_even_with_vacancy_link():
    def handler(url, params, headers, tracker):
        return FakeResponse(
            text='<a href="/vacancy/1">Подтвердите, что вы не робот</a>'
        )

    session = FakeSession(handler)
    parser = HHParser(session, make_config())
    with pytest.raises(SourceAccessError):
        asyncio.run(anext(parser.iter_vacancies(NOW, 100, 1)))
    assert len(session.calls) == 1


def test_hh_rejects_unrecognized_search_html_instead_of_advancing_scan():
    parser = HHParser(
        FakeSession(
            lambda url, params, headers, tracker: FakeResponse(
                text="<html><body>Unexpected page layout</body></html>",
                tracker=tracker,
            )
        ),
        make_config(),
    )

    async def collect():
        return [
            vacancy
            async for vacancy in parser.iter_vacancies(
                NOW - timedelta(days=7), page_size=100, max_pages=1
            )
        ]

    with pytest.raises(
        RuntimeError, match="did not contain recognizable vacancy cards"
    ):
        asyncio.run(collect())


def test_hh_does_not_return_partial_vacancy_if_detail_page_is_incomplete():
    def handler(url, params, _headers, tracker):
        if url.endswith("/search/vacancy"):
            if dict(params).get("page") == "0":
                return FakeResponse(text=hh_listing_page(("12345",)), tracker=tracker)
            return FakeResponse(
                text="<html><body>Ничего не найдено</body></html>", tracker=tracker
            )
        return FakeResponse(
            text="<html><body><h1>Missing description</h1></body></html>",
            tracker=tracker,
        )

    parser = HHParser(FakeSession(handler), make_config())

    async def collect():
        return [
            vacancy
            async for vacancy in parser.iter_vacancies(
                NOW - timedelta(days=7), page_size=100, max_pages=2
            )
        ]

    with pytest.raises(RuntimeError, match="All 1 hh vacancy cards failed"):
        asyncio.run(collect())


def test_habr_reads_frontend_api_and_loads_vacancy_cards_concurrently():
    api_items = [
        {
            "id": "987654",
            "title": "Python Developer",
            "url": "/vacancies/987654-python-developer",
            "published_at": "2026-12-15T10:00:00+03:00",
            "location": {"title": "Сургут"},
            "work_format": "hybrid",
        },
        {
            "id": "987655",
            "title": "Backend Developer",
            "url": "/vacancies/987655-backend-developer",
            "published_at": "2026-12-15T11:00:00+03:00",
            "remote": True,
        },
    ]
    details = """<html><head><script type="application/ld+json">
    {"@type":"JobPosting","title":"Python Developer",
     "description":"<p>Build APIs</p>","datePosted":"2026-12-15T10:00:00+03:00",
     "jobLocationType":"TELECOMMUTE"}
    </script></head><body></body></html>"""

    def handler(url, params, _headers, tracker):
        if url.endswith("/api/frontend/vacancies"):
            if params.get("page") == 1:
                return FakeResponse(
                    json_data={"list": {"items": api_items}}, tracker=tracker
                )
            return FakeResponse(json_data={"list": {"items": []}}, tracker=tracker)
        return FakeResponse(text=details, tracker=tracker)

    session = FakeSession(handler)
    parser = HabrParser(session, make_config())

    async def collect():
        return [
            vacancy
            async for vacancy in parser.iter_vacancies(
                published_from=NOW - timedelta(days=7), page_size=100, max_pages=3
            )
        ]

    vacancies = sorted(asyncio.run(collect()), key=lambda vacancy: vacancy.vacancy_id)

    assert [vacancy.vacancy_id for vacancy in vacancies] == [
        "habr:987654",
        "habr:987655",
    ]
    assert vacancies[0].responsibilities == "Build APIs"
    assert vacancies[0].work_format == "hybrid"
    assert vacancies[1].work_format == "remote"
    api_call = next(
        call for call in session.calls if "/api/frontend/vacancies" in call["url"]
    )
    assert api_call["headers"]["Accept"] == "application/json"
    assert api_call["params"] == {"page": 1, "per_page": 50}
    assert session.tracker["max_active"] >= 2


def test_habr_accepts_a_valid_empty_first_api_page():
    def handler(url, params, _headers, tracker):
        assert url.endswith("/api/frontend/vacancies")
        return FakeResponse(json_data={"list": {"items": []}}, tracker=tracker)

    parser = HabrParser(FakeSession(handler), make_config())

    async def collect():
        return [
            vacancy
            async for vacancy in parser.iter_vacancies(
                published_from=NOW - timedelta(days=7), page_size=50, max_pages=2
            )
        ]

    assert asyncio.run(collect()) == []


def test_habr_rejects_nonempty_api_page_with_unrecognized_items():
    def handler(url, params, _headers, tracker):
        assert url.endswith("/api/frontend/vacancies")
        return FakeResponse(
            json_data={"list": {"items": [{"unexpected": "schema"}]}},
            tracker=tracker,
        )

    parser = HabrParser(FakeSession(handler), make_config())

    async def collect():
        return [
            vacancy
            async for vacancy in parser.iter_vacancies(
                published_from=NOW - timedelta(days=7), page_size=50, max_pages=2
            )
        ]

    with pytest.raises(RuntimeError, match="no recognizable vacancy records"):
        asyncio.run(collect())


def test_habr_does_not_return_partial_vacancy_if_detail_page_is_incomplete():
    def handler(url, params, _headers, tracker):
        if url.endswith("/api/frontend/vacancies"):
            if params.get("page") == 1:
                return FakeResponse(
                    json_data={
                        "list": {
                            "items": [
                                {
                                    "id": "987654",
                                    "title": "Python Developer",
                                    "href": "/vacancies/987654-python-developer",
                                    "publishedDate": {"date": "2026-12-15T10:00:00Z"},
                                }
                            ]
                        }
                    },
                    tracker=tracker,
                )
            return FakeResponse(json_data={"list": {"items": []}}, tracker=tracker)
        return FakeResponse(
            text="<html><body><h1>Vacancy</h1></body></html>", tracker=tracker
        )

    parser = HabrParser(FakeSession(handler), make_config())

    async def collect():
        return [
            vacancy
            async for vacancy in parser.iter_vacancies(
                published_from=NOW - timedelta(days=7), page_size=50, max_pages=2
            )
        ]

    with pytest.raises(RuntimeError, match="All 1 habr vacancy cards failed"):
        asyncio.run(collect())


def test_habr_normalizes_frontend_api_fields_without_losing_hybrid_or_schedule():
    item = {
        "id": 1000167801,
        "href": "/vacancies/1000167801-python-developer",
        "title": "Python Developer",
        "publishedDate": {"date": "2026-12-15T13:27:20+03:00"},
        "locations": [{"title": "Москва"}],
        "remoteWork": False,
        "employment": {"title": "Полный день"},
        "workFormat": "hybrid",
    }

    vacancy = HabrParser._normalize_listing_item(item, "https://career.habr.com")

    assert vacancy is not None
    assert vacancy["external_id"] == "1000167801"
    assert vacancy["url"] == ("https://career.habr.com/vacancies/1000167801")
    assert vacancy["published_at"] == datetime.fromisoformat(
        "2026-12-15T10:27:20+00:00"
    )
    assert vacancy["city"] == "Москва"
    assert vacancy["work_format"] == "hybrid"
    assert vacancy["schedule"] is None


def test_habr_work_format_keeps_hybrid_and_handles_boolean_remote():
    assert HabrParser._work_format({"work_format": "hybrid"}) == "hybrid"
    assert HabrParser._work_format({"remote": True}) == "remote"


def test_vacancy_contract_uses_source_prefixed_id_and_event_aliases():
    vacancy = Vacancy(
        vacancyId="hh:12345",
        source=PlatformSource.HH,
        externalId="12345",
        url="https://hh.ru/vacancy/12345",
        title="Backend Developer",
        responsibilities="Разрабатывать API",
        workFormat="hybrid",
    )
    event = VacancyUpsertedEvent(
        eventId="b3adf06c-3a64-4b6c-81b7-ef5f6b2cf0a1",
        type="vacancy.upserted",
        version=1,
        occurredAt=NOW,
        payload=vacancy,
    )

    serialized = event.model_dump(mode="json", by_alias=True)
    assert serialized["type"] == "vacancy.upserted"
    assert serialized["payload"]["vacancyId"] == "hh:12345"
    assert serialized["payload"]["workFormat"] == "hybrid"
    with pytest.raises(ValidationError):
        Vacancy(
            vacancyId="12345",
            source=PlatformSource.HH,
            externalId="12345",
            url="https://hh.ru/vacancy/12345",
            title="Backend Developer",
        )


def test_vacancy_contract_rejects_blank_responsibilities():
    with pytest.raises(ValidationError):
        Vacancy(
            vacancyId="hh:12345",
            source=PlatformSource.HH,
            externalId="12345",
            url="https://hh.ru/vacancy/12345",
            title="Backend Developer",
            responsibilities="   ",
        )


def test_application_candidate_uses_source_prefixed_vacancy_id():
    from packages.applications.models import ApplicationCandidate

    candidate = ApplicationCandidate(
        source=PlatformSource.HH,
        vacancy_id="12345",
        resume_id="resume-1",
    )
    already_prefixed = ApplicationCandidate(
        source=PlatformSource.HABR,
        vacancy_id="habr:1000167801",
        resume_id="resume-2",
    )

    assert candidate.vacancy_id == "hh:12345"
    assert already_prefixed.vacancy_id == "habr:1000167801"
    with pytest.raises(ValidationError):
        ApplicationCandidate(
            source=PlatformSource.HH,
            vacancy_id="habr:1000167801",
            resume_id="resume-3",
        )


def test_application_action_accepts_habr_vacancy_slug_url():
    from packages.applications.models import ApplicationAction

    action = ApplicationAction(
        reason="employer_questions_required",
        vacancy_url="https://career.habr.com/vacancies/1000167801-python-developer",
        instructions="Ответьте на вопросы работодателя.",
    )

    assert action.vacancy_url.endswith("1000167801-python-developer")


def test_kafka_publisher_uses_vacancy_id_as_key_and_expected_event_contract():
    event_id = uuid4()
    claim_token = uuid4()
    row = {
        "vacancy_id": "hh:12345",
        "source": "hh",
        "external_id": "12345",
        "url": "https://hh.ru/vacancy/12345",
        "title": "Backend Developer",
        "responsibilities": "Разрабатывать API",
        "published_at": NOW,
        "city": "Москва",
        "work_format": "hybrid",
        "schedule": None,
        "revision": 3,
        "pending_event_id": event_id,
        "event_occurred_at": NOW,
    }

    class Repository:
        async def claim_vacancies(self, **_kwargs):
            return claim_token, [row]

        async def mark_vacancy_shipped(self, vacancy_id, revision, token):
            assert vacancy_id == "hh:12345"
            assert revision == 3
            assert token == claim_token
            return True

        async def mark_publish_failed(self, *_args, **_kwargs):
            raise AssertionError("successful publish must not be marked as failed")

    class Producer:
        def __init__(self):
            self.messages = []

        async def send_and_wait(self, topic, *, key, value):
            self.messages.append((topic, key, value))

    producer = Producer()
    publisher = KafkaPublisher(Repository(), producer, make_config())

    published = asyncio.run(publisher.publish_once())

    assert published == 1
    assert len(producer.messages) == 1
    topic, key, value = producer.messages[0]
    assert topic == "vacancies.upserted.v1"
    assert key == b"hh:12345"
    event = json.loads(value)
    assert event["eventId"] == str(event_id)
    assert event["type"] == "vacancy.upserted"
    assert event["version"] == 1
    assert event["payload"]["vacancyId"] == "hh:12345"
    assert event["payload"]["externalId"] == "12345"
    assert event["payload"]["revision"] == 3
    assert event["payload"]["workFormat"] == "hybrid"


def test_kafka_publisher_schedules_retry_after_send_failure():
    event_id = uuid4()
    claim_token = uuid4()
    row = {
        "vacancy_id": "hh:12345",
        "source": "hh",
        "external_id": "12345",
        "url": "https://hh.ru/vacancy/12345",
        "title": "Backend Developer",
        "responsibilities": "Разрабатывать API",
        "published_at": NOW,
        "city": "Москва",
        "work_format": "hybrid",
        "schedule": None,
        "revision": 1,
        "pending_event_id": event_id,
        "event_occurred_at": NOW,
    }

    class Repository:
        def __init__(self):
            self.failure = None

        async def claim_vacancies(self, **_kwargs):
            return claim_token, [row]

        async def mark_publish_failed(self, *args):
            self.failure = args

        async def mark_vacancy_shipped(self, *_args):
            raise AssertionError("failed publish must not be marked as shipped")

    class Producer:
        async def send_and_wait(self, *_args, **_kwargs):
            raise OSError("temporary Kafka outage")

    repository = Repository()
    publisher = KafkaPublisher(repository, Producer(), make_config())

    published = asyncio.run(publisher.publish_once())

    assert published == 0
    assert repository.failure is not None
    assert repository.failure[0:3] == ("hh:12345", 1, claim_token)
    assert repository.failure[4] == 60


def test_habr_uses_api_timestamp_and_ignores_negative_remote_text():
    from unittest.mock import AsyncMock

    parser = HabrParser(None, make_config())
    listing = parser._normalize_listing_item(
        {
            "id": 1000171097,
            "title": "Manager",
            "publishedDate": {"date": "2027-01-01T18:31:28+03:00"},
            "remoteWork": False,
            "workFormat": "office",
            "employment": "full_time",
        },
        "https://career.habr.com",
    )
    parser._get_html = AsyncMock(return_value="""<script type="application/ld+json">
    {"@type":"JobPosting","datePosted":"2026-12-11","employmentType":"FULL_TIME",
    "description":"Офис, удалённая работа не предусмотрена."}</script>""")
    result = asyncio.run(parser._fetch_details(listing))
    assert result.published_at.isoformat() == "2027-01-01T15:31:28+00:00"
    assert result.work_format == "office"
    assert result.schedule is None


def test_recheck_only_changed_and_failed_details():
    from unittest.mock import AsyncMock
    from services.parser.pipeline import run_platform_pass

    config = make_config()
    now = datetime.now(timezone.utc)
    items = [
        dict(id=i, title="Backend", publishedAt=(now - timedelta(days=1)).isoformat())
        for i in range(1, 6)
    ]
    items[1]["updatedAt"] = now.isoformat()
    recent = now - timedelta(minutes=10)
    items[2]["updatedAt"] = (recent - timedelta(minutes=10)).isoformat()
    checked = {"2": recent, "3": recent, "4": now - timedelta(hours=2), "5": recent}
    repo = AsyncMock()
    repo.get_checkpoint.return_value = recent
    repo.detail_checks.side_effect = lambda *_: checked

    def handler(url, params, headers, tracker):
        if params:
            return FakeResponse(json_data={"list": items, "meta": {"totalPages": 1}})
        if url.endswith("/1"):
            raise TimeoutError
        return FakeResponse(text='<div class="vacancy-description">Build</div>')

    session = FakeSession(handler)
    parser = HabrParser(session, config)
    result = asyncio.run(run_platform_pass(parser.source, parser, repo, config))
    assert result["scanned"] == 2
    assert [
        call["url"].split("/")[-1] for call in session.calls if not call["params"]
    ] == ["1", "2", "4"]
    repo.save_checkpoint.assert_awaited_once()
    checked.update({"2": now, "4": now})
    repo.save_checkpoint.reset_mock()
    with pytest.raises(RuntimeError, match="All 1 habr"):
        asyncio.run(run_platform_pass(parser.source, parser, repo, config))
    repo.save_checkpoint.assert_not_awaited()


def test_old_card_fallback_date_excluded_and_missing_date_is_not_success():
    from unittest.mock import AsyncMock
    from services.parser.pipeline import run_platform_pass

    repo = AsyncMock()
    repo.get_checkpoint.return_value = None
    repo.detail_checks.return_value = {}
    config = make_config()
    parser = HabrParser(None, config)
    parser._get_json = AsyncMock(
        return_value={"list": [{"id": 123, "title": "API"}], "meta": {"totalPages": 1}}
    )
    parser._get_html = AsyncMock(
        return_value='<script type="application/ld+json">{"@type":"JobPosting","datePosted":"2020-01-01","description":"Build"}</script>'
    )
    result = asyncio.run(run_platform_pass(parser.source, parser, repo, config))
    assert not result["scanned"]
    repo.upsert_vacancy.assert_not_awaited()
    repo.save_checkpoint.reset_mock()
    parser._get_html.return_value = '<div class="vacancy-description">Build</div>'
    with pytest.raises(RuntimeError, match="All 1 habr"):
        asyncio.run(run_platform_pass(parser.source, parser, repo, config))
    repo.save_checkpoint.assert_not_awaited()
