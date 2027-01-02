import asyncio

from packages.matching import Item, Requested, Result
from ..embeddings import Embeddings, similarity
from .repository import MatchingRepository


def matches_city(vacancy, profile) -> bool:
    if (
        vacancy["work_format"] not in {"office", "hybrid"}
        or profile["willing_to_relocate"]
    ):
        return True
    city = (vacancy["city"] or "").strip().casefold()
    preferred = profile["city"].strip().casefold()
    return not city or not preferred or city == preferred


def rank(vacancies, resumes, model: str) -> list[Item]:
    ranked = []
    for vacancy in vacancies:
        if vacancy["embedding_model"] != model:
            raise ValueError("Reindex vacancies before changing the embedding model")
        resume_id, vector = resumes[vacancy["source"]]
        score = similarity(vector, vacancy["embedding"])
        date = vacancy["published_at"]
        item = Item(
            vacancy_id=vacancy["vacancy_id"],
            vacancy_revision=vacancy["vacancy_revision"],
            resume_id=resume_id,
            score=score,
        )
        ranked.append(
            (
                (-score, -date.timestamp() if date else float("inf"), item.vacancy_id),
                item,
            )
        )
    ranked.sort(key=lambda pair: pair[0])
    return [item for _, item in ranked]


class MatchingService:
    def __init__(self, repository: MatchingRepository, embeddings: Embeddings):
        self.repository = repository
        self.embeddings = embeddings

    async def handle(self, event: Requested):
        job = event.payload
        if await self.repository.completed(job.job_id):
            return
        model = self.embeddings.name
        snapshot = await self.repository.snapshot(job, model)
        if snapshot is None:  # Account no longer exists.
            return
        profile, cursor, resumes, vacancies = snapshot
        vacancies = [row for row in vacancies if matches_city(row, profile)]
        vectors = {}
        for resume in resumes:
            vector = resume["embedding"]
            if vector is None:
                vector = await self.embeddings.encode(resume["text"], resume=True)
                await self.repository.cache(resume["resume_id"], model, vector)
            vectors[resume["source"]] = resume["resume_id"], vector
        items = await asyncio.to_thread(rank, vacancies, vectors, model)
        await self.repository.save(
            Result(
                job_id=job.job_id,
                user_id=job.user_id,
                settings_revision=job.settings_revision,
                index_cursor=cursor,
                items=items,
            )
        )
