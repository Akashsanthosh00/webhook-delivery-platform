FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app
COPY receiver ./receiver
COPY scripts ./scripts

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000
# One image, three roles. Override the command for the worker / beat / migrations:
#   api    (default)  uvicorn app.main:app
#   worker            celery -A app.worker.celery_app:celery_app worker --pool=threads
#   beat              celery -A app.worker.celery_app:celery_app beat
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
