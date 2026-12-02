.PHONY: help install dev dev-db dev-api dev-worker dev-pw-worker dev-web migrate test lint check docker-local docker-down generate-keys

help:
	@echo "Paystubr Developer Commands:"
	@echo "  make install       Install backend (uv) and frontend (npm) dependencies"
	@echo "  make generate-keys Create .env from .env.example with fresh cryptographic keys"
	@echo "  make dev-db        Start PostgreSQL 16 locally via Docker Compose"
	@echo "  make migrate       Apply Alembic database migrations (including RLS policies)"
	@echo "  make dev           Run native local API, worker, and SvelteKit dev servers"
	@echo "  make docker-local  Build & run full containerized stack on http://localhost:8080"
	@echo "  make docker-down   Stop local Docker stack"
	@echo "  make test          Run backend pytest suite and frontend vitest/svelte-check"
	@echo "  make lint          Run ruff, mypy, and frontend type checks"

install:
	cd backend && uv sync --all-extras
	cd frontend && npm install

generate-keys:
	@if [ ! -f .env ]; then \
		cp .env.example .env; \
		MASTER=$$(python3 -c "import secrets, base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"); \
		SESSION=$$(python3 -c "import secrets, base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"); \
		python3 -c "from pathlib import Path; p = Path('.env'); s = p.read_text(); s = s.replace('VAULT_MASTER_KEY=dev-only-32-byte-master-key-change-in-prod!!', f'VAULT_MASTER_KEY={\"$$MASTER\"}').replace('SESSION_SECRET_KEY=dev-only-replace-me-with-32-byte-secret-key-0000', f'SESSION_SECRET_KEY={\"$$SESSION\"}'); p.write_text(s)"; \
		echo "Created .env with fresh VAULT_MASTER_KEY and SESSION_SECRET_KEY."; \
	else \
		echo ".env already exists; skipping."; \
	fi

dev-db:
	docker compose -f deploy/docker-compose.dev.yml up -d --wait

migrate:
	cd backend && uv run alembic upgrade head

dev-api:
	cd backend && uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

dev-worker:
	cd backend && uv run python -m app.workers.cli --queues default

dev-pw-worker:
	cd backend && uv run python -m app.workers.cli --queues playwright --concurrency 1

dev-web:
	cd frontend && npm run dev

dev: dev-db migrate
	@echo "Starting native API (:8000), worker, and SvelteKit (:5173)..."
	trap 'kill 0' INT TERM; \
	(cd backend && uv run uvicorn app.main:app --reload --port 8000) & \
	(cd backend && uv run python -m app.workers.cli --queues default,playwright --concurrency 2) & \
	(cd frontend && npm run dev) & \
	wait

docker-local: generate-keys
	docker compose --env-file .env -f deploy/docker-compose.local.yml up --build

docker-down:
	docker compose -f deploy/docker-compose.local.yml down

test:
	cd backend && uv run pytest
	cd frontend && npm run check && npm run test

lint:
	cd backend && uv run ruff check app tests && uv run mypy app
	cd frontend && npm run check
