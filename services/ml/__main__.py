import asyncio
import os
import asyncpg
from .indexing.consumer import VacancyConsumer
from .indexing.repository import VacancyIndexRepository, ensure_schema
from .indexing.service import IndexingService

async def main() -> None:
    # Берем URL базы данных из переменных окружения (как правило, он лежит в .env файле проекта)
    # Если переменной нет, используем стандартную локальную строку подключения
    db_url = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/postgres")
    
    # Создаем пул подключений напрямую через asyncpg
    pool = await asyncpg.create_pool(dsn=db_url)
    await ensure_schema(pool)
    
    # Собираем наш ML-сервис
    repo = VacancyIndexRepository(pool)
    service = IndexingService(repo)
    consumer = VacancyConsumer(
        bootstrap_servers=os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
        topic=os.getenv("KAFKA_TOPIC", "vacancies.upserted.v1"),
        group_id="ml-indexing",
        service=service,
    )
    
    print("ML Indexing service started successfully!")
    await consumer.start()

if __name__ == "__main__":
    asyncio.run(main())