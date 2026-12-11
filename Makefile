.PHONY: setup-be setup-fe up-browser down-browser lint format typecheck test test-replay test-all migrate dev-be dev-fe verify

PYTHON := backend/.venv/Scripts/python
ifeq ($(OS),)
	PYTHON := backend/.venv/bin/python
endif

setup-be:
	python -m venv backend/.venv
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -e "backend[dev]"
	$(PYTHON) -m patchright install chromium

setup-fe:
	cd frontend && npm install

up-browser:
	docker compose up -d lightpanda

down-browser:
	docker compose down

lint:
	$(PYTHON) -m ruff check backend/src backend/tests
	$(PYTHON) -m ruff format --check backend/src backend/tests

format:
	$(PYTHON) -m ruff check --fix backend/src backend/tests
	$(PYTHON) -m ruff format backend/src backend/tests

typecheck:
	$(PYTHON) -m mypy backend/src

test:
	$(PYTHON) -m pytest backend/tests/unit -v

test-replay:
	$(PYTHON) -m pytest backend/tests/unit/test_browser_replay.py -v

test-all:
	$(PYTHON) -m pytest backend/tests -v

verify: lint typecheck test

migrate:
	$(PYTHON) -m alembic -c backend/alembic.ini upgrade head

dev-be:
	$(PYTHON) -m uvicorn apply_os.api.main:app_factory --factory --app-dir backend/src --reload --host 127.0.0.1 --port 8000

dev-fe:
	cd frontend && npm run dev
