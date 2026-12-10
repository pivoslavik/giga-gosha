import asyncio
import json
import logging
import os
from uuid import uuid4

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from packages.applications.models import DispatchCommand, ApplicationCandidate

logger = logging.getLogger(__name__)

# Настройки Кафки из переменных окружения (мы их видели в .env)
KAFKA_BROKERS = os.getenv("KAFKA_BROKERS", "kafka:9092")
MATCHING_JOBS_TOPIC = os.getenv("KAFKA_MATCHING_TOPIC", "matching.jobs.v1")
MATCHING_RESULTS_TOPIC = "matching.results.v1" # Топик для ответов

async def generate_cover_letter(resume_text: str, vacancy_description: str) -> str:
    """
    ЗАГЛУШКА ДЛЯ LLM. Позже заменим на реальный вызов.
    """
    logger.info("Генерация сопроводительного письма (заглушка)...")
    await asyncio.sleep(1.5) # Имитация задержки сети
    
    return (
        f"Здравствуйте! Меня заинтересовала ваша вакансия. "
        f"Я обладаю нужными навыками (взято из резюме: {resume_text[:20]}...). "
        f"Готов обсудить детали на созвоне!"
    )

async def process_matching_request(request_data: dict) -> dict:
    """
    Обрабатывает одну задачу из Кафки и возвращает результат.
    """
    user_id = request_data.get("user_id")
    job_id = request_data.get("job_id")
    vacancy_id = request_data.get("vacancy_id", "vac_unknown")
    resume_text = request_data.get("resume_text", "Python-разработчик...")
    vacancy_desc = request_data.get("vacancy_description", "Ищем Python-разработчика...")
    
    logger.info(f"Принята задача на подбор: user_id={user_id}, job_id={job_id}")
    
    # 1. Генерируем письмо
    cover_letter = await generate_cover_letter(resume_text, vacancy_desc)
    
    # 2. Формируем результат для отправки боту
    result = {
        "job_id": job_id,
        "user_id": user_id,
        "candidate": ApplicationCandidate(
            source="hh",
            vacancy_id=vacancy_id,
            resume_id="resume_123",
            score=0.85,
            cover_letter=cover_letter
        ).model_dump(mode="json")
    }
    
    return result

async def consume_matching_jobs():
    """
    Главный цикл: слушаем Кафку, генерируем, отправляем ответ обратно.
    """
    consumer = AIOKafkaConsumer(
        MATCHING_JOBS_TOPIC,
        bootstrap_servers=KAFKA_BROKERS,
        group_id="ml-service-group",
        auto_offset_reset="earliest",
        value_deserializer=lambda v: json.loads(v.decode('utf-8'))
    )
    producer = AIOKafkaProducer(
        bootstrap_servers=KAFKA_BROKERS,
        value_serializer=lambda v: json.dumps(v).encode('utf-8')
    )

    # Ждем, пока Кафка поднимется
    await asyncio.sleep(5)
    await consumer.start()
    await producer.start()
    logger.info(f"ML Worker запущен. Слушаем топик {MATCHING_JOBS_TOPIC}...")

    try:
        async for msg in consumer:
            try:
                logger.info(f"Получено сообщение: {msg.value}")
                result = await process_matching_request(msg.value)
                
                # Отправляем результат обратно в Кафку (топик для бота)
                await producer.send_and_wait(MATCHING_RESULTS_TOPIC, result)
                logger.info(f"Результат отправлен в {MATCHING_RESULTS_TOPIC}: {result['job_id']}")
                
            except Exception as e:
                logger.error(f"Ошибка при обработке сообщения: {e}")
    finally:
        await consumer.stop()
        await producer.stop()