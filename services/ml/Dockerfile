FROM python:3.12.16-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl=7.88.1-10+deb12u15 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HF_HOME=/models OMP_NUM_THREADS=2
COPY services/ml/requirements.txt services/ml/requirements-base.txt /tmp/
RUN pip install --no-cache-dir --timeout 120 -r /tmp/requirements.txt
RUN mkdir -p /models && chown 65532:65532 /models
COPY packages/ packages/
COPY services/ml/ services/ml/

USER 65532:65532
CMD ["python", "-m", "services.ml"]
