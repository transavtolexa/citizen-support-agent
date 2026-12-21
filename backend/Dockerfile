FROM python:3.12-slim-bookworm AS base
ENV PYTHONPATH=/app/backend/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    useradd --system --uid 10001 --create-home citizen && \
    mkdir -p /run/citizen data/knowledge/raw data/knowledge/processed && \
    chown -R citizen /run/citizen data
COPY alembic.ini .
COPY backend/migrations backend/migrations
COPY backend/src backend/src
COPY data/knowledge/sources.json data/knowledge/
USER citizen

FROM base AS research
USER root
RUN install -d -o citizen -m 700 /research
ARG APP_REVISION
ENV APP_REVISION=$APP_REVISION PYTHONPATH=/app/backend/src:/app
COPY evaluation evaluation
COPY data/evaluation data/evaluation
USER citizen

FROM base AS runtime
