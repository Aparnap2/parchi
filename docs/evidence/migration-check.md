# Migration Check Evidence

- **Database:** PostgreSQL 16 (`parchi-pg-dev`, `127.0.0.1:55432/parchi_test`)
- **Tool:** Alembic (`>=1.14,<1.15`) + SQLAlchemy 2

## Commands Executed
```bash
uv run python scripts/prepare_test_db.py
ADMIN_DATABASE_URL="postgresql+psycopg://postgres:postgres@127.0.0.1:55432/parchi_test" uv run alembic check
```

## Observed Output
```text
INFO  [alembic.runtime.migration] Running upgrade  -> 0001, Initial parchi schema (PRD §7).
INFO  [alembic.runtime.migration] Running upgrade 0001 -> 0002, Row Level Security, runtime role and audit guards (PRD §7.3, §8.5).
No new upgrade operations detected.
```

- Clean upgrade from empty `public` schema to `head` (`0002`): **PASS**
- Model vs migration drift (`alembic check`): **PASS (no drift)**
- Runtime role activation (`parchi_app` set to `LOGIN` without superuser/BYPASSRLS): **PASS**
