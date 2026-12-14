# Shortfilm dev commands. Backend on :8000, UI on :5173 (proxies /api to the backend).

.PHONY: setup dev backend frontend test lint build app app-dev app-clean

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

# The Mac app, with its own Python inside: desktop/build/Shortfilm.app
app: build
	cd desktop && pnpm install --frozen-lockfile && scripts/bundle-python.sh
	cd desktop && pnpm tauri build --config src-tauri/tauri.bundle.json
	rm -rf desktop/build/Shortfilm.app
	mv desktop/src-tauri/target/release/bundle/macos/Shortfilm.app desktop/build/
	@echo "Built desktop/build/Shortfilm.app: drag it to Applications."

# The app window on this repo's own backend and built UI, without bundling anything.
app-dev: build
	cd desktop/src-tauri && cargo run

# Compiled Rust takes a few GB; the built app is kept.
app-clean:
	rm -rf desktop/src-tauri/target desktop/build/python desktop/build/icons
