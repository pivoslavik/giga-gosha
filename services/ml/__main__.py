import asyncio
import logging
from packages.runtime.health import serve_health
from services.ml.worker import consume_matching_jobs

async def main():
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger(__name__)
    logger.info("Запуск ML сервиса...")
    
    # Временно запускаем консьюмер напрямую, чтобы увидеть ошибку, если она есть
    try:
        await consume_matching_jobs()
    except Exception as e:
        logger.error(f"Критическая ошибка в консьюмере: {e}", exc_info=True)
    
    # await serve_health("ml") # Временно отключаем, чтобы сервис не висел

if __name__ == "__main__":
    asyncio.run(main())