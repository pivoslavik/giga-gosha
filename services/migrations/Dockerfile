FROM python:3.12.16-slim-bookworm

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY services/migrations/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY packages/ packages/
COPY services/migrations/ services/migrations/
COPY infra/postgres/migrations/ infra/postgres/migrations/
USER 65532:65532
CMD ["python", "-m", "services.migrations"]
