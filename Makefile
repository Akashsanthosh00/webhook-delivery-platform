.PHONY: install test lint fmt up down demo logs migrate

install:
	cd backend && pip install -r requirements-dev.txt

test:
	cd backend && pytest --cov=app --cov-report=term-missing

lint:
	cd backend && ruff check . && ruff format --check .

fmt:
	cd backend && ruff check . --fix && ruff format .

up:
	docker compose up -d --build

down:
	docker compose down -v

demo:
	cd backend && python scripts/demo.py

logs:
	docker compose logs -f api worker beat

migrate:
	cd backend && alembic upgrade head