.PHONY: install db run test lint
install:  ## Python 3.11 or newer
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
db:       ## PostgreSQL in Docker, on the default port
	docker run -d --name fashimi-db -p 127.0.0.1:5432:5432 -e POSTGRES_USER=fashimi -e POSTGRES_PASSWORD=fashimi -e POSTGRES_DB=fashimi postgres:16-alpine
run:
	.venv/bin/fashimi serve --demo
test:
	.venv/bin/pytest -q
lint:
	.venv/bin/ruff check . && .venv/bin/ruff format --check .
