import asyncio
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock

from services.parser.config import ParserConfig
from services.parser.parsers.hh import HHParser

FIXTURES = Path(__file__).parent / "fixtures/parser"


def parser():
    return HHParser(None, ParserConfig(_env_file=".env.example"))


def test_hh_uses_state_even_if_dom_has_only_one_card():
    hh = parser()
    for page, ids in enumerate(
        [[139250196, 139082674, 138765030], [141083157, 139779491, 141054800]]
    ):
        html = (FIXTURES / f"hh-{page}.html").read_text()
        if page == 0:
            html += '<a href="/vacancy/139250196?from=search">One visible card</a>'
        items, paging, _ = hh._parse_page(html)
        assert [int(r["external_id"]) for r in items] == ids
        assert all(r["published_at"] and r["changed_at"] for r in items)
        assert paging["next"]["page"] == page + 1
        if page == 0:
            assert items[0]["url"] == "https://hh.ru/vacancy/139250196"
            assert items[0]["city"] == "Санкт-Петербург"
            assert items[0]["work_format"] == "office"
            assert items[0]["schedule"] == "fullDay"


def test_hh_splits_capped_day_by_roles_and_stops_on_last_page():
    hh = parser()
    calls = []

    async def get(url, *, params):
        roles = [v for k, v in params if k == "professional_role"]
        assert dict(params)["page"] == "0"
        assert dict(params)["date_from"] == dict(params)["date_to"] == "01.01.2027"
        calls.append(roles)
        total = 3 if len(roles) > 1 else 1
        return (
            '<template id="HH-Lux-InitialState">{"vacancySearchResult":{'
            '"vacancies":[{"vacancyId":123,"name":"Go"}],'
            '"paging":{"next":{"disabled":true}},"totalResults":'
            + str(total)
            + "}}</template>"
        )

    hh._get_html = get

    async def scan():
        day = date(2027, 1, 1)
        return [page async for page in hh._range(day, day, [10, 25], 2, 10)]

    assert len(asyncio.run(scan())) == 3
    assert calls == [["10", "25"], ["10"], ["25"]]


def test_hh_detail_fallback_and_canonical_link():
    hh = parser()
    items, _, _ = hh._parse_page('<a href="/vacancy/123?page=1">Backend</a>')
    hh._get_html = AsyncMock(return_value="""
        <script type="application/ld+json">{"@type":"JobPosting","datePosted":"2026-12-15T14:10:12.876+03:00"}</script>
        <div data-qa="work-schedule-by-days-text">График: 5/2</div>
        <div data-qa="work-formats-text">Формат работы: на&nbsp;месте работодателя</div>
        <div data-qa="vacancy-description">API</div>
    """)
    result = asyncio.run(hh._fetch_details(items[0]))
    assert str(result.url) == "https://hh.ru/vacancy/123"
    assert result.work_format == "office" and result.schedule == "fullDay"
    assert result.published_at.isoformat() == "2026-12-15T11:10:12.876000+00:00"
