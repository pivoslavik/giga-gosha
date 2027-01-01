FROM python:3.12.16-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl=7.88.1-10+deb12u15 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1

COPY services/bot/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

COPY packages/db/ packages/db/
COPY packages/kafka/ packages/kafka/
COPY packages/matching/ packages/matching/
COPY packages/runtime/ packages/runtime/
COPY packages/applications/ packages/applications/
COPY packages/platforms/ packages/platforms/
COPY packages/contracts/ packages/contracts/
COPY services/bot/ services/bot/

USER 65532:65532

CMD ["python", "-m", "services.bot"]
