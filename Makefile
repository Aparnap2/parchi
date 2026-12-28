.PHONY: lint format-check typecheck unit test db-test api-check security scope traceability docs-links mocks replay-suite contracts evidence verify test-live-llm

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
	uv run python -c "import json; d=json.load(open('mocks/mockoon-environment.json')); eps={r['endpoint'] for r in d['routes']}; req={'v2/chat/completions','doc-ai/v1/job/extract','doc-ai/v1/job/:job_id/status','doc-ai/v1/job/:job_id/results','speech-to-text'}; assert d['lastMigration']==33 and req<=eps, eps-req; print('mocks OK:', sorted(eps))"
	uv run pytest tests/contracts/test_sarvam_adapters.py -q

test-live-llm:
	PARCHI_LIVE_LLM=1 uv run pytest tests/live -m live_llm -q

replay-suite:
	uv run parchi replay --suite nights_25 --itc-eligible false --report-out var/replay/report.json

verify: lint format-check typecheck scope traceability docs-links contracts security db-test test mocks replay-suite
