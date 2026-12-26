"""Security boundary tests: webhook auth, internal key, callback size and uploads."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from parchi.api.app import create_app
from parchi.config import Settings
from parchi.errors import ConflictError, ValidationError
from parchi.services.callbacks import encode_callback_data
from parchi.services.challans import validate_document


@pytest.mark.security
def test_webhook_rejects_missing_or_wrong_secret() -> None:
    app = create_app(settings=Settings(telegram_webhook_secret="expected-secret"))
    client = TestClient(app)
    r_missing = client.post("/telegram/webhook", json={"update_id": 1})
    assert r_missing.status_code == 401
    r_wrong = client.post(
        "/telegram/webhook",
        json={"update_id": 1},
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
    )
    assert r_wrong.status_code == 401


@pytest.mark.security
def test_tool_api_rejects_missing_internal_key() -> None:
    app = create_app(settings=Settings(telegram_webhook_secret="expected-secret"))
    client = TestClient(app)
    resp = client.post(
        "/api/v1/tools/resolve_sku_alias",
        json={
            "telegram_user_id": 1001,
            "payload": {"query_text": "onion", "language": "en"},
        },
    )
    assert resp.status_code == 401


@pytest.mark.security
def test_callback_data_respects_telegram_64_byte_limit() -> None:
    encoded = encode_callback_data("approve_order", "a" * 22)
    assert len(encoded.encode("utf-8")) <= 64
    with pytest.raises(ConflictError):
        encode_callback_data("a" * 40, "b" * 40)


@pytest.mark.security
def test_document_upload_rejects_oversized_and_unsupported_mime() -> None:
    limit = Settings().max_upload_bytes
    with pytest.raises(ValidationError):
        validate_document("image/jpeg", b"x" * (limit + 1))
    with pytest.raises(ValidationError):
        validate_document("application/x-msdownload", b"MZ")
