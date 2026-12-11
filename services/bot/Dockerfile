FROM python:3.12.16-slim-bookworm

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY services/bot/requirements.txt ./services/bot/requirements.txt
RUN pip install --no-cache-dir -r services/bot/requirements.txt

COPY packages/ packages/
COPY services/bot/ services/bot/

USER 65532:65532

CMD ["python", "-m", "services.bot"]
