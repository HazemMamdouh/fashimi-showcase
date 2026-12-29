.PHONY: install db run test lint
install:  ## Any Python 3.8+ can start this. uv then fetches Python 3.12 and the exact versions in uv.lock
	python3 -m venv .uv && .uv/bin/python -m pip install -q --upgrade pip uv && .uv/bin/uv sync --extra dev
db:       ## PostgreSQL in Docker, on port 5433, so it does not clash with a local PostgreSQL
	docker run -d --name fashimi-db -p 127.0.0.1:5433:5432 -e POSTGRES_USER=fashimi -e POSTGRES_PASSWORD=fashimi -e POSTGRES_DB=fashimi postgres:16-alpine
run:
	.venv/bin/fashimi serve --demo
test:
	.venv/bin/pytest -q
lint:
	.venv/bin/ruff check . && .venv/bin/ruff format --check .
