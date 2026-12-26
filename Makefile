.PHONY: lint format-check typecheck unit test db-test api-check security scope traceability docs-links mocks replay-suite contracts evidence verify

lint:
	uv run ruff check src migrations tests scripts

format-check:
	uv run ruff format --check src migrations tests scripts

typecheck:
	uv run mypy src

unit:
	uv run pytest tests/unit -q

test:
	uv run pytest -q

db-test:
	uv run python scripts/check_rls_schema.py
	uv run pytest tests/db -q

api-check:
	uv run python scripts/export_openapi.py --check
	uv run pytest tests/contracts -q

contracts: api-check

security:
	uv run semgrep scan --config security/semgrep/parchi.yml --error src
	uv run pytest tests/security -q

scope:
	uv run python scripts/check_scope.py

traceability:
	uv run python scripts/check_traceability.py

docs-links:
	uv run python scripts/check_docs_links.py

evidence:
	uv run python scripts/generate_evidence.py

mocks:
	uv run python -c "import json; d=json.load(open('mocks/mockoon-environment.json')); assert d['lastMigration']==33 and len(d['routes'])>=3; print('mocks OK')"

replay-suite:
	uv run parchi replay --suite nights_25 --itc-eligible false --report-out var/replay/report.json

verify: lint format-check typecheck scope traceability docs-links contracts security db-test test mocks replay-suite
