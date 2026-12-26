"""Contract tests: OpenAPI drift, tool JSON Schemas, mocks and Schemathesis."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
import schemathesis
from fastapi.testclient import TestClient

from parchi.api.app import create_app
from parchi.config import PROJECT_ROOT, Settings
from parchi.errors import ProviderUnavailableError
from parchi.providers.factory import build_recorded_provider, load_recorded_fixtures


@pytest.mark.contract
def test_openapi_and_tool_schema_snapshots_have_no_drift() -> None:
    proc = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "export_openapi.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout


@pytest.mark.contract
def test_mockoon_environment_structure_and_routes() -> None:
    data = json.loads((PROJECT_ROOT / "mocks" / "mockoon-environment.json").read_text())
    assert data["lastMigration"] == 33
    route_ids = {r["uuid"] for r in data["routes"]}
    child_ids = {c["uuid"] for c in data["rootChildren"] if c["type"] == "route"}
    assert route_ids == child_ids
    assert len(route_ids) >= 3
    for route in data["routes"]:
        if route["endpoint"].endswith(("/status", "/results")):
            assert any(resp["statusCode"] == 200 for resp in route["responses"])
            continue
        statuses = {resp["statusCode"] for resp in route["responses"]}
        assert 200 in statuses
        assert any(code >= 400 for code in statuses)
    endpoints = {r["endpoint"] for r in data["routes"]}
    assert "v2/chat/completions" in endpoints
    assert "doc-ai/v1/job/extract" in endpoints
    assert "doc-ai/v1/job/:job_id/status" in endpoints
    assert "doc-ai/v1/job/:job_id/results" in endpoints
    assert "speech-to-text" in endpoints


@pytest.mark.contract
def test_wiremock_mappings_are_valid_json() -> None:
    mappings = sorted((PROJECT_ROOT / "mocks" / "wiremock" / "mappings").glob("*.json"))
    assert len(mappings) >= 3
    for path in mappings:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert "request" in data and "response" in data


@pytest.mark.contract
def test_recorded_provider_missing_fixture_fails_loudly() -> None:
    fixtures = load_recorded_fixtures(PROJECT_ROOT / "mocks" / "recorded" / "fixtures.json")
    assert "c01_veg_indent" in fixtures
    bundle = build_recorded_provider(PROJECT_ROOT / "mocks" / "recorded" / "fixtures.json")
    with pytest.raises(ProviderUnavailableError):
        bundle.llm.parse_intent(fixture_key="does_not_exist", text="hello", language="en")


@pytest.mark.contract
def test_schemathesis_health_and_openapi_contract() -> None:
    schemathesis.experimental.OPEN_API_3_1.enable()
    base = Settings()
    settings = Settings(
        telegram_webhook_secret="test-secret-key",
        database_url=base.test_database_url,
    )
    app = create_app(settings=settings)
    schema = schemathesis.from_dict(app.openapi())
    endpoint = schema["/health"]["GET"]
    client = TestClient(app)
    case = endpoint.make_case()
    response = client.request(case.method, case.formatted_path)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "parchi"
    assert body["database"] is True


@pytest.mark.contract
def test_health_returns_503_when_database_unreachable() -> None:
    class _BrokenEngine:
        def connect(self) -> None:
            raise RuntimeError("db down")

    app = create_app(engine=_BrokenEngine())
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["database"] is False
