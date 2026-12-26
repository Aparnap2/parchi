"""FastAPI application: health, Telegram webhook and owner-authorized exports."""

from __future__ import annotations

import hmac
import json
import uuid
from datetime import date
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from parchi import __version__
from parchi.bot.orchestrator import MediaLoader, process_update
from parchi.config import Settings, get_settings, resolve_path
from parchi.db.base import create_db_engine, org_session
from parchi.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ParchiError,
    StaleApprovalError,
    ValidationError,
)
from parchi.providers.factory import ProviderBundle, build_providers
from parchi.services import exports
from parchi.services.auth import resolve_actor
from parchi.services.outbox import MessageSender, RecordingMessageSender, default_sender
from parchi.storage.local import DocumentStorage, default_storage


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str
    service: str
    version: str
    database: bool | None = None


class WebhookResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    duplicate: bool = False
    status: str = "processed"


class MonthlyExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_user_id: int = Field(gt=0)
    outlet_id: uuid.UUID
    period_start: date
    period_end: date


class ExportJobResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    export_type: str
    filename: str
    row_count: int
    status: str


class MonthlyExportResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    jobs: list[ExportJobResponse]


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    error: str
    code: str


def _error(status_code: int, exc: ParchiError) -> JSONResponse:
    payload = ErrorResponse(error=exc.message, code=exc.code)
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


def _status_for(exc: ParchiError) -> int:
    if isinstance(exc, ValidationError):
        return 422
    if isinstance(exc, AuthorizationError):
        return 403
    if isinstance(exc, NotFoundError):
        return 404
    if isinstance(exc, (ConflictError, StaleApprovalError)):
        return 409
    return 400


def create_app(
    *,
    settings: Settings | None = None,
    engine: Any | None = None,
    providers: ProviderBundle | None = None,
    sender: MessageSender | None = None,
    storage: DocumentStorage | None = None,
    media_loader: MediaLoader | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    app = FastAPI(
        title="parchi API",
        version=__version__,
        description=(
            "Zero-dashboard Telegram procurement and delivery-challan reconciliation desk. "
            "No vendor is contacted automatically; money is computed deterministically."
        ),
    )
    app.state.settings = cfg
    app.state.engine = engine
    app.state.providers = providers
    app.state.sender = sender
    app.state.storage = storage
    app.state.media_loader = media_loader

    def get_engine() -> Any:
        if app.state.engine is None:
            app.state.engine = create_db_engine(cfg.database_url)
        return app.state.engine

    def get_providers() -> ProviderBundle:
        if app.state.providers is None:
            app.state.providers = build_providers(cfg)
        return cast(ProviderBundle, app.state.providers)

    def get_sender() -> MessageSender:
        if app.state.sender is None:
            app.state.sender = (
                default_sender(cfg) if cfg.telegram_bot_token else (RecordingMessageSender())
            )
        return cast(MessageSender, app.state.sender)

    def get_storage() -> DocumentStorage:
        if app.state.storage is None:
            app.state.storage = default_storage(cfg)
        return cast(DocumentStorage, app.state.storage)

    @app.exception_handler(ParchiError)
    async def parchi_error_handler(_request: Request, exc: ParchiError) -> JSONResponse:
        return _error(_status_for(exc), exc)

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        database_ok: bool | None = None
        try:
            with get_engine().connect() as connection:
                database_ok = connection.execute(text("SELECT 1")).scalar_one() == 1
        except Exception:
            database_ok = False
        return HealthResponse(
            status="ok",
            service="parchi",
            version=__version__,
            database=database_ok,
        )

    @app.post(
        "/telegram/webhook",
        response_model=WebhookResponse,
        responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    async def telegram_webhook(
        request: Request,
        x_telegram_bot_api_secret_token: str | None = Header(default=None),
    ) -> WebhookResponse | JSONResponse:
        expected = cfg.telegram_webhook_secret
        if not expected:
            return _error(503, ParchiError("Telegram webhook secret is not configured"))
        provided = x_telegram_bot_api_secret_token or ""
        if not hmac.compare_digest(provided, expected):
            return _error(401, AuthorizationError("Invalid Telegram webhook secret"))
        try:
            raw = json.loads(await request.body())
        except (ValueError, json.JSONDecodeError):
            return _error(422, ValidationError("Webhook body must be valid JSON"))
        if not isinstance(raw, dict):
            return _error(422, ValidationError("Webhook body must be a JSON object"))
        result = process_update(
            get_engine(),
            raw,
            providers=get_providers(),
            sender=get_sender(),
            storage=get_storage(),
            settings=cfg,
            media_loader=app.state.media_loader,
        )
        return WebhookResponse(ok=result.accepted, duplicate=result.duplicate, status=result.status)

    @app.post("/api/v1/exports/monthly", response_model=MonthlyExportResponse)
    def monthly_export(
        body: MonthlyExportRequest,
        x_internal_api_key: str | None = Header(default=None),
    ) -> MonthlyExportResponse | JSONResponse:
        expected = cfg.telegram_webhook_secret
        if not expected:
            return _error(503, ParchiError("Internal API key is not configured"))
        if not hmac.compare_digest(x_internal_api_key or "", expected):
            return _error(401, AuthorizationError("Invalid internal API key"))
        if body.period_end < body.period_start:
            return _error(422, ValidationError("period_end must not precede period_start"))
        db = get_engine()
        actor = resolve_actor(db, body.telegram_user_id)
        output_dir = _export_dir(cfg, actor.organization_id, body.period_start, body.period_end)
        with org_session(db, str(actor.organization_id)) as session:
            jobs = exports.export_monthly_pack(
                session,
                actor=actor,
                outlet_id=body.outlet_id,
                period_start=body.period_start,
                period_end=body.period_end,
                output_dir=output_dir,
            )
            response = [
                ExportJobResponse(
                    id=job.id,
                    export_type=job.export_type,
                    filename=str((job.payload_meta or {}).get("filename", "")),
                    row_count=job.row_count,
                    status=job.status,
                )
                for job in jobs
            ]
        return MonthlyExportResponse(jobs=response)

    return app


def _export_dir(
    settings: Settings, organization_id: uuid.UUID, period_start: date, period_end: date
) -> Path:
    return (
        resolve_path(settings.storage_root)
        / "exports"
        / str(organization_id)
        / f"{period_start.isoformat()}_{period_end.isoformat()}"
    )


app = create_app()
