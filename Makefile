# Shortfilm dev commands. Backend on :8000, UI on :5173 (proxies /api to the backend).

.PHONY: setup dev backend frontend test lint build

setup:
	cd backend && uv sync
	cd frontend && pnpm install

backend:
	cd backend && uv run uvicorn shortfilm.main:app --reload --port 8000

frontend:
	cd frontend && pnpm dev

# Run both; Ctrl-C stops both.
dev:
	@trap 'kill 0' INT TERM; \
	(cd backend && uv run uvicorn shortfilm.main:app --reload --port 8000) & \
	(cd frontend && pnpm dev) & \
	wait

test:
	cd backend && uv run pytest -q

lint:
	cd backend && uv run ruff check . && uv run ruff format --check .
	cd frontend && pnpm typecheck

build:
	cd frontend && pnpm build
