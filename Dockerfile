FROM node:22-slim AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv/backend

COPY backend/requirements.txt .
RUN pip install -r requirements.txt

COPY backend/alembic.ini .
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY backend/receiver ./receiver
COPY backend/scripts ./scripts
COPY backend/start.sh .
RUN chmod +x start.sh
COPY --from=ui /ui/dist /srv/frontend/dist

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
# One image, three roles. Override the command for the worker / beat / migrations:
#   api    (default)  uvicorn app.main:app
#   worker            celery -A app.worker.celery_app:celery_app worker --pool=threads
#   beat              celery -A app.worker.celery_app:celery_app beat
CMD ["/srv/backend/start.sh"]
