.PHONY: install dev migrate test lint lock

install:
	pip install -r requirements-dev.lock
	pip install --no-deps -e .

# Re-resolve the pinned dependency locks after changing pyproject.toml or to take
# upgrades on purpose. Needs uv (`pip install uv`). Run `make test` afterwards.
# requirements.lock is what the Docker image installs (Python 3.12, Linux, hashed).
lock:
	uv pip compile pyproject.toml --python-version 3.12 --python-platform x86_64-unknown-linux-gnu \
		--generate-hashes --upgrade -o requirements.lock
	uv pip compile pyproject.toml --extra dev --universal --python-version 3.12 \
		-c requirements.lock -o requirements-dev.lock

dev:
	uvicorn app.main:app --reload --port 8000

migrate:
	alembic upgrade head

test:
	pytest -v --cov=app --cov-report=term-missing

lint:
	ruff check app tests
	ruff format --check app tests
