from hashlib import sha256
from typing import Literal

from pydantic import model_validator

from packages.vacancies import Vacancy, VacancyUpsertedEvent
from ..embeddings import Embeddings
from .repository import IndexRepository
from .specializations import classify


class Upserted(VacancyUpsertedEvent):
    type: Literal["vacancy.upserted"]
    version: Literal[1]

    @model_validator(mode="after")
    def validate_index_fields(self):
        vacancy = self.payload
        if not vacancy.external_id.isascii() or not vacancy.external_id.isdecimal():
            raise ValueError("Unsupported platform vacancy identifier")
        if vacancy.published_at and vacancy.published_at.tzinfo is None:
            raise ValueError("Expected timezone-aware publication timestamp")
        if vacancy.revision > 2**31 - 1:
            raise ValueError("Revision out of range")
        return self


class IndexService:
    def __init__(self, repository: IndexRepository, embeddings: Embeddings):
        self.repository = repository
        self.embeddings = embeddings

    async def handle(self, event: Upserted):
        await self.index(event.payload)

    async def index(self, vacancy: Vacancy):
        previous = await self.repository.current(vacancy.vacancy_id)
        if previous and previous["vacancy_revision"] >= vacancy.revision:
            return
        digest = sha256(vacancy.responsibilities.encode()).hexdigest()
        if (
            previous
            and previous["responsibilities_hash"] == digest
            and previous["embedding_model"] == self.embeddings.name
        ):
            vector = previous["embedding"]
        else:
            vector = await self.embeddings.encode(vacancy.responsibilities)
        labels = classify(vacancy.title, vacancy.responsibilities)
        await self.repository.save(
            vacancy, labels, digest, vector, self.embeddings.name
        )
