FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    WORKFLOWX_DISABLE_DOTENV=1 \
    ENVIRONMENT=production \
    DEBUG=false \
    UVICORN_WORKERS=2

WORKDIR /app

# Create a dedicated non-root runtime user and private attachment directory.
RUN groupadd --system --gid 10001 workflowx && \
    useradd --system --uid 10001 --gid workflowx --home-dir /app --no-create-home workflowx

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations

RUN mkdir -p /app/var/private/attachments && \
    chown -R workflowx:workflowx /app

USER workflowx

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS:-2} --proxy-headers"]
