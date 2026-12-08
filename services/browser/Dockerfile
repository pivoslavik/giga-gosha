FROM python:3.12.16-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    HOME=/tmp/browser-home \
    XDG_CONFIG_HOME=/tmp/browser-config \
    XDG_CACHE_HOME=/tmp/browser-cache

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        xvfb \
        x11vnc \
        x11-xkb-utils \
    && rm -rf /var/lib/apt/lists/*

COPY services/browser/requirements.txt /tmp/browser-requirements.txt

RUN pip install --no-cache-dir -r /tmp/browser-requirements.txt \
    && playwright install --with-deps chromium \
    && chmod -R a+rX /ms-playwright \
    && rm -f /tmp/browser-requirements.txt \
    && rm -rf /var/lib/apt/lists/*

ARG NOVNC_VERSION=v1.6.0

RUN curl --fail --location \
        "https://github.com/novnc/noVNC/archive/refs/tags/${NOVNC_VERSION}.tar.gz" \
        --output /tmp/novnc.tar.gz \
    && mkdir -p /opt/noVNC \
    && tar -xzf /tmp/novnc.tar.gz \
        --directory /opt/noVNC \
        --strip-components=1 \
    && rm /tmp/novnc.tar.gz

RUN groupadd --gid 65532 browser \
    && useradd \
        --uid 65532 \
        --gid 65532 \
        --no-log-init \
        --home-dir /tmp/browser-home \
        --shell /usr/sbin/nologin \
        browser \
    && mkdir -p /state/browser \
    && chown 65532:65532 /state/browser \
    && chmod 0700 /state/browser

COPY packages/ packages/
COPY services/browser/ services/browser/
COPY services/browser/entrypoint.sh /usr/local/bin/browser-entrypoint

RUN chmod 0755 /usr/local/bin/browser-entrypoint

USER 65532:65532

EXPOSE 8080

ENTRYPOINT ["/usr/local/bin/browser-entrypoint"]
CMD ["python", "-m", "services.browser"]
