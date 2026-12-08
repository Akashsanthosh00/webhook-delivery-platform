.PHONY: install test lint fmt up down demo logs migrate

install:
	pip install -r requirements-dev.txt

test:
	pytest --cov=app --cov-report=term-missing

lint:
	ruff check . && ruff format --check .

fmt:
	ruff check . --fix && ruff format .

up:
	docker compose up -d --build

down:
	docker compose down -v

demo:
	python scripts/demo.py

logs:
	docker compose logs -f api worker beat

migrate:
	alembic upgrade head
