
FROM python:3.12.16-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Устанавливаем зависимости Telegram-бота.
COPY services/bot/requirements.txt ./services/bot/requirements.txt

RUN pip install --no-cache-dir \
    -r services/bot/requirements.txt

# Копируем общие пакеты проекта.
COPY packages/runtime/ packages/runtime/
COPY packages/contracts/ packages/contracts/

# Копируем код бота.
COPY services/bot/ services/bot/

USER 65532:65532

CMD ["python", "-m", "services.bot"]
