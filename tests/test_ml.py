import asyncio
import json
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from aiokafka.structs import TopicPartition
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from packages import kafka
from packages.applications.models import Application
from packages.contracts.resumes import MAX_RESUME_SIZE
from packages.matching import Requested
from services.bot.features.resumes.client import ResumeParsingClient, ResumeParseFailed
from services.integration.applications.preparation import MLCoverLetters
from services.ml.cover_letter.client import LetterClient
from services.ml.cover_letter.service import LetterService
from services.ml.indexing.specializations import classify
from services.ml.matching.service import rank
from services.ml.resume_parsing.service import describe
from services.ml.runtime import http_app


def pdf(text=None):
    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=800)
    if text:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 14 Tf 50 700 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
    content = BytesIO()
    writer.write(content)
    return content.getvalue()


def test_pdf_from_bot():
    async def check():
        async with TestServer(http_app(None)) as server, ClientSession() as session:
            client = ResumeParsingClient(session, str(server.make_url("/")))
            async with session.get(server.make_url("/health")) as response:
                assert await response.json() == {"service": "ml", "status": "ok"}
            document = pdf("Last position: Backend engineer")
            parsed = await client.parse("cv.pdf", document)
            assert parsed.text == "Last position: Backend engineer"
            assert parsed.last_position_title == "Backend engineer"
            assert parsed.title == "Backend engineer"
            for bad in (
                b"%PDF-not a PDF",
                b"no",
                pdf(),
                document.ljust(MAX_RESUME_SIZE + 1, b" "),
            ):
                with pytest.raises(ResumeParseFailed):
                    await client.parse("bad.pdf", bad)

    asyncio.run(check())


def test_title_and_position_are_independent():
    result = describe(
        "r",
        "Желаемая должность и зарплата\nGo-разработчик\nОпыт работы\n2024–2026\nООО Пример\nBackend-инженер",
    )
    assert result.title == "Go-разработчик"
    assert result.last_position_title == "Backend-инженер"
    assert describe("r", "Только навыки").last_position_title is None


def test_generation_contract():
    async def check():
        calls = []

        async def generate(request):
            body = await request.json()
            assert request.headers["Authorization"] == "Bearer test"
            context = json.loads(body["messages"][1]["content"])
            calls.append(context)
            if context["answers"]:
                data = {"coverLetter": "Работал с Go.", "questionsForUser": []}
            else:
                data = {
                    "coverLetter": None,
                    "questionsForUser": [
                        {"questionId": "start", "text": "Когда сможете начать?"}
                    ],
                }
            return web.json_response(
                {"choices": [{"message": {"content": json.dumps(data)}}]}
            )

        provider = web.Application()
        provider.router.add_post("/v1/chat/completions", generate)
        async with TestServer(provider) as endpoint, ClientSession() as session:
            repository = AsyncMock()
            repository.context.return_value = {
                "resume": "Работал с Go.",
                "responsibilities": "API на Go",
            }
            model = LetterClient(session, str(endpoint.make_url("/v1")), "test", "test")
            async with TestServer(http_app(LetterService(repository, model))) as server:
                client = MLCoverLetters(session, str(server.make_url("/")))
                app = Application(
                    application_id=uuid4(),
                    user_id=1,
                    source="hh",
                    vacancy_id="hh:1",
                    vacancy_revision=1,
                    resume_id="r",
                    questions=[
                        {"questionId": "start", "text": "Когда сможете начать?"}
                    ],
                )
                assert (await client.generate(app)).questions[0].question_id == "start"
                answered = app.model_copy(update={"answers": {"start": "Завтра"}})
                assert (await client.generate(answered)).cover_letter == "Работал с Go."
                assert calls[1]["answers"] == answered.answers
                repository.context.return_value = None
                with pytest.raises(RuntimeError, match="409"):
                    await client.generate(app)
                assert len(calls) == 2
                repository.context.return_value = {}
                model.url = ""
                with pytest.raises(RuntimeError, match="503"):
                    await client.generate(app)

    asyncio.run(check())


def test_classification_and_stable_ranking():
    assert "development" in classify("Стажёр", "Разрабатывать сервисы на Go")
    assert "testing" in classify("QA", "Автотесты")
    assert "development" not in classify("Дизайнер", "Logo design")
    assert "ml" in classify("Data Scientist", "Python")
    date = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def row(identifier, published=date):
        return dict(
            vacancy_id=f"hh:{identifier}",
            vacancy_revision=1,
            source="hh",
            published_at=published,
            embedding=[1.0, 0.0],
            embedding_model="m",
        )

    rows = [row(3, None), row(2), row(1), row(4, date.replace(day=2))]
    assert [item.vacancy_id for item in rank(rows, {"hh": ("r", [1.0, 0.0])}, "m")] == [
        "hh:4",
        "hh:1",
        "hh:2",
        "hh:3",
    ]
    with pytest.raises(ValueError):
        rank(rows, {}, "different")


def test_consumer_does_not_commit_failed_work():
    async def check():
        message = SimpleNamespace(
            topic="t", key=b"1", partition=1, offset=4, value=b"bad"
        )
        client, producer, handle = AsyncMock(), AsyncMock(), AsyncMock()
        client.__aiter__.return_value = [message]
        await kafka.consume(
            client, producer, "dlq", Requested, lambda e: e.payload.user_id, handle
        )
        producer.send_and_wait.assert_awaited_once()
        client.commit.assert_awaited_once_with({TopicPartition("t", 1): 5})
        handle.assert_not_awaited()
        client.reset_mock()
        message.value = (
            Requested(
                type="matching.requested",
                version=1,
                eventId="e",
                occurredAt=datetime.now(timezone.utc),
                payload=dict(
                    jobId="j",
                    userId="1",
                    settingsRevision=1,
                    resumeIdsBySource={"hh": "r"},
                    search={"mode": "incremental", "afterIndexCursor": 2},
                ),
            )
            .model_dump_json(by_alias=True)
            .encode()
        )
        handle.side_effect = RuntimeError
        with pytest.raises(RuntimeError):
            await kafka.consume(
                client, producer, "dlq", Requested, lambda e: e.payload.user_id, handle
            )
        client.commit.assert_not_awaited()
        client.stop.assert_awaited_once()

    asyncio.run(check())
