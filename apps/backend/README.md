# CyberForge backend

FastAPI application. See the [root README](../../README.md) for the platform
overview and [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md) for design.

## Run it

```bash
pip install -e ".[dev]" -e ../../sdk/python
alembic upgrade head
uvicorn app.main:app --reload
```

Requires PostgreSQL. Redis, MinIO and Docker are optional — each has a working
fallback.

## Test it

```bash
pytest                      # 335 tests, ~35s, no external services
pytest -m unit              # pure logic
pytest --cov=app
```

The suite runs on in-memory SQLite with fake Docker and storage adapters, so it
works offline on a clean checkout.

## Check it

```bash
ruff check . && ruff format .
mypy app
alembic check               # fails if models and migrations have drifted
```

## Layout

```
app/
  core/          config, security, RBAC, errors, logging, metrics, middleware
  db/            engine, base, migrations, seed
  models/        SQLAlchemy 2.0 models (20 tables)
  schemas/       Pydantic contracts
  repositories/  all SQL
  services/      business logic
  api/v1/        thin endpoints
  plugins/       plugin loader
```

Dependencies point inward: `api → services → repositories → models`, with `core`
at the bottom importing nothing above it.

## CLI

```bash
python -m app.cli --help
python -m app.cli health          # dependency health as JSON
python -m app.cli routes          # every registered route
python -m app.cli seed --demo     # example content
```
