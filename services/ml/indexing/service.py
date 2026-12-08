from datetime import datetime, timezone
from .models import VacancyUpsertedEvent, VacancyIndexRecord
from .embeddings import compute_embedding, compute_hash
from .repository import VacancyIndexRepository

class IndexingService:
    def __init__(self, repo: VacancyIndexRepository):
        self.repo = repo

    async def handle_event(self, event: VacancyUpsertedEvent) -> None:
        # 1. Проверяем, не устарела ли вакансия
        current_rev = await self.repo.get_current_revision(event.vacancy_id)
        if current_rev is not None and event.revision <= current_rev:
            return  # Пропускаем старую ревизию

        # 2. Определяем специализации (простой парсер по словам)
        specializations = self._determine_specializations(event.title, event.responsibilities)
        
        # 3. Считаем хеш и эмбеддинг
        resp_hash = compute_hash(event.responsibilities)
        embedding = compute_embedding(event.responsibilities)

        # 4. Формируем запись
        record = VacancyIndexRecord(
            vacancy_id=event.vacancy_id,
            vacancy_revision=event.revision,
            source=event.source,
            title=event.title,
            published_at=event.published_at,
            city=event.city,
            work_format=event.work_format,
            schedule=event.schedule,
            specializations=specializations,
            responsibilities_hash=resp_hash,
            embedding=embedding,
            embedding_model="all-MiniLM-L6-v2",
            index_cursor=0, # Это поле перезапишется в репозитории
            indexed_at=datetime.now(timezone.utc),
        )
        
        # 5. Сохраняем в базу
        await self.repo.upsert(record)

    def _determine_specializations(self, title: str, responsibilities: str) -> list[str]:
        text = (title + " " + responsibilities).lower()
        specs = []
        if any(w in text for w in ("backend", "бэкенд", "python", "java", "go", "с++")):
            specs.append("backend")
        if any(w in text for w in ("frontend", "фронтенд", "react", "vue", "javascript")):
            specs.append("frontend")
        if any(w in text for w in ("qa", "тестировщик", "тестирование")):
            specs.append("qa")
        return specs