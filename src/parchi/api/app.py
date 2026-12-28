"""FastAPI application: health, Telegram webhook and owner-authorized exports."""

from __future__ import annotations

import hmac
import json
import uuid
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text

from parchi import __version__
from parchi.bot.media import TelegramMediaLoader
from parchi.bot.orchestrator import MediaLoader, process_update
from parchi.config import Settings, get_settings, get_tax_registry, get_units_registry, resolve_path
from parchi.db.base import create_db_engine, org_session
from parchi.db.models import ChallanReconciliation, Outlet, PurchaseOrder
from parchi.errors import (
    AuthorizationError,
    ConflictError,
    NotFoundError,
    ParchiError,
    StaleApprovalError,
    ValidationError,
)
from parchi.providers.factory import ProviderBundle, build_providers
from parchi.services import exports, landed_cost, settlements
from parchi.services.auth import Actor, require_permission, resolve_actor
from parchi.services.catalog import load_rate_cards, load_sku_catalog
from parchi.services.outbox import MessageSender, RecordingMessageSender, default_sender
from parchi.storage.local import DocumentStorage, default_storage
from parchi.tools.draft_vendor_message import VendorMessageEntity, draft_vendor_message
from parchi.tools.get_vendor_offers import get_vendor_offers
from parchi.tools.reconcile_challan import ReconciliationContext, reconcile_challan
from parchi.tools.resolve_sku_alias import resolve_sku_alias
from parchi.tools.schemas import (
    DraftVendorMessageInput,
    DraftVendorMessageOutput,
    GetVendorOffersInput,
    GetVendorOffersOutput,
    ReconcileChallanInput,
    ReconcileChallanOutput,
    ResolveSkuAliasInput,
    ResolveSkuAliasOutput,
    SimulateDishMarginInput,
    SimulateDishMarginOutput,
)
from parchi.tools.simulate_dish_margin import simulate_dish_margin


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


class ResolveSkuAliasApiRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_user_id: int = Field(gt=0)
    payload: ResolveSkuAliasInput


class GetVendorOffersApiRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_user_id: int = Field(gt=0)
    payload: GetVendorOffersInput


class SimulateDishMarginApiRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_user_id: int = Field(gt=0)
    ingredient_costs_paise_per_base_unit: dict[str, int]
    payload: SimulateDishMarginInput


class ReconcileChallanApiRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_user_id: int = Field(gt=0)
    payload: ReconcileChallanInput


class DraftVendorMessageApiRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    telegram_user_id: int = Field(gt=0)
    payload: DraftVendorMessageInput


class SettlementChannelEnum(StrEnum):
    direct_bank = "direct_bank"
    cash = "cash"
    upi = "upi"
    aggregator_payout_offset = "aggregator_payout_offset"
    vendor_credit = "vendor_credit"
    unknown = "unknown"


class PaymentStatusEnum(StrEnum):
    unpaid = "unpaid"
    partially_paid = "partially_paid"
    paid = "paid"
    unknown = "unknown"


class ClassifySettlementApiRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    telegram_user_id: int = Field(gt=0)
    purchase_order_id: uuid.UUID
    settlement_channel: SettlementChannelEnum | None = None
    payment_status: PaymentStatusEnum | None = None
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_classification_field(self) -> ClassifySettlementApiRequest:
        if self.settlement_channel is None and self.payment_status is None:
            raise ValueError("Provide settlement_channel or payment_status")
        return self


class SettlementClassificationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    purchase_order_id: uuid.UUID
    settlement_channel: SettlementChannelEnum
    classification_source: str
    payment_status: PaymentStatusEnum
    override_note: str | None
    updated_at: datetime


class ReviewAnomalyApiRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    telegram_user_id: int = Field(gt=0)
    outlet_id: uuid.UUID
    anomaly_id_prefix: str | None = Field(
        default=None, min_length=8, max_length=36, pattern=r"^[0-9a-fA-F-]+$"
    )
    note: str = Field(min_length=1, max_length=500)


class AnomalyReviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: uuid.UUID
    observation_id: uuid.UUID
    anomaly_status: str
    review_status: str
    baseline_version: str
    reviewed_at: datetime | None
    review_note: str | None


def _error(status_code: int, exc: ParchiError) -> JSONResponse:
    payload = ErrorResponse(error=exc.message, code=exc.code)
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


MAX_WEBHOOK_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB JSON guard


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

    def get_media_loader() -> MediaLoader | None:
        if app.state.media_loader is None and cfg.telegram_bot_token:
            loader = TelegramMediaLoader(
                cfg.telegram_bot_token,
                base_url=cfg.telegram_api_base_url,
            )
            app.state.media_loader = lambda event: (
                loader.download(event.file_id) if event.file_id else b""
            )
        return cast(MediaLoader | None, app.state.media_loader)

    def authorize_internal(api_key: str | None, telegram_user_id: int, permission: str) -> Actor:
        expected = cfg.telegram_webhook_secret
        if not expected:
            raise ParchiError("Internal API key is not configured")
        if not hmac.compare_digest(api_key or "", expected):
            raise AuthorizationError("Invalid internal API key")
        actor = resolve_actor(get_engine(), telegram_user_id)
        require_permission(actor, permission)
        return actor

    @app.exception_handler(ParchiError)
    async def parchi_error_handler(_request: Request, exc: ParchiError) -> JSONResponse:
        return _error(_status_for(exc), exc)

    @app.get(
        "/health",
        response_model=HealthResponse,
        responses={503: {"model": HealthResponse}},
    )
    def health() -> HealthResponse | JSONResponse:
        database_ok = False
        try:
            with get_engine().connect() as connection:
                database_ok = connection.execute(text("SELECT 1")).scalar_one() == 1
        except Exception:
            database_ok = False
        if not database_ok:
            degraded = HealthResponse(
                status="degraded",
                service="parchi",
                version=__version__,
                database=False,
            )
            return JSONResponse(status_code=503, content=degraded.model_dump(mode="json"))
        return HealthResponse(
            status="ok",
            service="parchi",
            version=__version__,
            database=True,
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
        raw_body = await request.body()
        if len(raw_body) > MAX_WEBHOOK_BODY_BYTES:
            return _error(413, ValidationError("Webhook payload exceeds maximum allowed size"))
        try:
            raw = json.loads(raw_body)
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
            media_loader=get_media_loader(),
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

    @app.post(
        "/api/v1/tools/resolve_sku_alias",
        response_model=ResolveSkuAliasOutput,
        responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def tool_resolve_sku_alias(
        body: ResolveSkuAliasApiRequest,
        x_internal_api_key: str | None = Header(default=None),
    ) -> ResolveSkuAliasOutput | JSONResponse:
        if not cfg.telegram_webhook_secret:
            return _error(503, ParchiError("Internal API key is not configured"))
        if not hmac.compare_digest(x_internal_api_key or "", cfg.telegram_webhook_secret):
            return _error(401, AuthorizationError("Invalid internal API key"))
        actor = authorize_internal(x_internal_api_key, body.telegram_user_id, "submit_indent")
        with org_session(get_engine(), str(actor.organization_id)) as session:
            catalog = load_sku_catalog(session, actor.organization_id)
            return resolve_sku_alias(body.payload, catalog, units_registry=get_units_registry())

    @app.post(
        "/api/v1/tools/get_vendor_offers",
        response_model=GetVendorOffersOutput,
        responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def tool_get_vendor_offers(
        body: GetVendorOffersApiRequest,
        x_internal_api_key: str | None = Header(default=None),
    ) -> GetVendorOffersOutput | JSONResponse:
        if not cfg.telegram_webhook_secret:
            return _error(503, ParchiError("Internal API key is not configured"))
        if not hmac.compare_digest(x_internal_api_key or "", cfg.telegram_webhook_secret):
            return _error(401, AuthorizationError("Invalid internal API key"))
        actor = authorize_internal(x_internal_api_key, body.telegram_user_id, "view_offers")
        with org_session(get_engine(), str(actor.organization_id)) as session:
            outlet_uuid = uuid.UUID(body.payload.outlet_id)
            outlet = session.get(Outlet, outlet_uuid)
            if outlet is None or outlet.organization_id != actor.organization_id:
                raise NotFoundError("Outlet not found")
            cards = load_rate_cards(session, actor.organization_id)
            return get_vendor_offers(
                body.payload,
                cards,
                outlet_state_code=outlet.state_code,
                tax_registry=get_tax_registry(),
                units_registry=get_units_registry(),
            )

    @app.post(
        "/api/v1/tools/simulate_dish_margin",
        response_model=SimulateDishMarginOutput,
        responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def tool_simulate_dish_margin(
        body: SimulateDishMarginApiRequest,
        x_internal_api_key: str | None = Header(default=None),
    ) -> SimulateDishMarginOutput | JSONResponse:
        if not cfg.telegram_webhook_secret:
            return _error(503, ParchiError("Internal API key is not configured"))
        if not hmac.compare_digest(x_internal_api_key or "", cfg.telegram_webhook_secret):
            return _error(401, AuthorizationError("Invalid internal API key"))
        authorize_internal(x_internal_api_key, body.telegram_user_id, "view_offers")
        return simulate_dish_margin(
            body.payload,
            body.ingredient_costs_paise_per_base_unit,
            units_registry=get_units_registry(),
            tax_registry=get_tax_registry(),
        )

    @app.post(
        "/api/v1/tools/reconcile_challan",
        response_model=ReconcileChallanOutput,
        responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def tool_reconcile_challan(
        body: ReconcileChallanApiRequest,
        x_internal_api_key: str | None = Header(default=None),
    ) -> ReconcileChallanOutput | JSONResponse:
        if not cfg.telegram_webhook_secret:
            return _error(503, ParchiError("Internal API key is not configured"))
        if not hmac.compare_digest(x_internal_api_key or "", cfg.telegram_webhook_secret):
            return _error(401, AuthorizationError("Invalid internal API key"))
        actor = authorize_internal(x_internal_api_key, body.telegram_user_id, "confirm_delivery")
        from decimal import Decimal

        from sqlalchemy import select

        from parchi.db.models import PurchaseOrderLine, Sku, SkuPack
        from parchi.domain.records import PoLineRecord
        from parchi.services.challans import _po_received_context

        with org_session(get_engine(), str(actor.organization_id)) as session:
            po_id = uuid.UUID(body.payload.purchase_order_id)
            delivery_id = uuid.UUID(body.payload.delivery_id)
            po = session.get(PurchaseOrder, po_id)
            if po is None or po.organization_id != actor.organization_id:
                raise NotFoundError("Purchase order not found")
            po_lines = list(
                session.execute(
                    select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id)
                )
                .scalars()
                .all()
            )
            previous, packs = _po_received_context(session, po, delivery_id)
            records: list[PoLineRecord] = []
            for line in po_lines:
                pack = session.get(SkuPack, line.pack_id)
                sku = session.get(Sku, line.sku_id)
                records.append(
                    PoLineRecord(
                        id=str(line.id),
                        sku_id=str(line.sku_id),
                        pack_id=str(line.pack_id),
                        sku_name=sku.canonical_name if sku else "",
                        pack_label=pack.pack_label if pack else "",
                        pack_base_quantity=Decimal(pack.base_quantity) if pack else Decimal(0),
                        pack_base_unit=pack.base_unit if pack else "",
                        ordered_pack_count=line.ordered_pack_count,
                        ordered_base_qty=Decimal(line.ordered_base_qty),
                        ordered_rate_paise=line.unit_rate_paise,
                        gst_rate_bps=line.gst_rate_bps,
                        itc_status=line.itc_status,
                    )
                )
            context = ReconciliationContext(
                po_lines=tuple(records),
                received_packs=packs,
                previous_received=previous,
            )
            return reconcile_challan(
                body.payload,
                context,
                reconciliation_id=str(uuid.uuid4()),
                units_registry=get_units_registry(),
            )

    @app.post(
        "/api/v1/tools/draft_vendor_message",
        response_model=DraftVendorMessageOutput,
        responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def tool_draft_vendor_message(
        body: DraftVendorMessageApiRequest,
        x_internal_api_key: str | None = Header(default=None),
    ) -> DraftVendorMessageOutput | JSONResponse:
        if not cfg.telegram_webhook_secret:
            return _error(503, ParchiError("Internal API key is not configured"))
        if not hmac.compare_digest(x_internal_api_key or "", cfg.telegram_webhook_secret):
            return _error(401, AuthorizationError("Invalid internal API key"))
        actor = authorize_internal(x_internal_api_key, body.telegram_user_id, "view_offers")
        from parchi.db.models import Vendor
        from parchi.tools.draft_vendor_message import VendorMessageLine

        with org_session(get_engine(), str(actor.organization_id)) as session:
            entity_id = uuid.UUID(body.payload.entity_id)
            if body.payload.purpose == "purchase_order":
                po = session.get(PurchaseOrder, entity_id)
                if po is None or po.organization_id != actor.organization_id:
                    raise NotFoundError("Purchase order not found")
                outlet = session.get(Outlet, po.outlet_id)
                vendor = session.get(Vendor, po.vendor_id)
                entity = VendorMessageEntity(
                    entity_id=str(po.id),
                    purpose="purchase_order",
                    state=po.state,
                    version=po.version,
                    approved_version=po.approved_version,
                    approval_actor_role="owner" if po.approved_by else None,
                    vendor_name=vendor.vendor_name if vendor else "",
                    outlet_name=outlet.name if outlet else "",
                    reference=po.po_number,
                    delivery_date=po.delivery_date.isoformat(),
                    delivery_slot=po.delivery_slot,
                    lines=(VendorMessageLine(item_name="Order lines", quantity_text="see PO"),),
                    total_paise=po.gross_cash_paise,
                )
            else:
                recon = session.get(ChallanReconciliation, entity_id)
                if recon is None or recon.organization_id != actor.organization_id:
                    raise NotFoundError("Reconciliation not found")
                po = session.get(PurchaseOrder, recon.purchase_order_id)
                outlet = session.get(Outlet, po.outlet_id) if po else None
                vendor = session.get(Vendor, po.vendor_id) if po else None
                entity = VendorMessageEntity(
                    entity_id=str(recon.id),
                    purpose="short_supply_credit_note",
                    state=recon.owner_review_status,
                    version=recon.version,
                    approved_version=recon.version
                    if recon.owner_review_status == "CREDIT_NOTE_DRAFT_APPROVED"
                    else None,
                    approval_actor_role="owner"
                    if recon.owner_review_status == "CREDIT_NOTE_DRAFT_APPROVED"
                    else None,
                    vendor_name=vendor.vendor_name if vendor else "",
                    outlet_name=outlet.name if outlet else "",
                    reference=f"CN-DRAFT-{str(recon.id).split('-')[0].upper()}",
                    delivery_date=None,
                    delivery_slot=None,
                    lines=(),
                    total_paise=recon.total_shortage_paise + recon.total_price_variance_paise,
                )
            return draft_vendor_message(body.payload, entity, draft_id=str(uuid.uuid4()))

    @app.post(
        "/api/v1/purchases/settlement",
        response_model=SettlementClassificationResponse,
        responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def classify_settlement(
        body: ClassifySettlementApiRequest,
        x_internal_api_key: str | None = Header(default=None),
    ) -> SettlementClassificationResponse | JSONResponse:
        if not cfg.telegram_webhook_secret:
            return _error(503, ParchiError("Internal API key is not configured"))
        if not hmac.compare_digest(x_internal_api_key or "", cfg.telegram_webhook_secret):
            return _error(401, AuthorizationError("Invalid internal API key"))
        actor = authorize_internal(
            x_internal_api_key, body.telegram_user_id, "classify_purchase_settlement"
        )
        with org_session(get_engine(), str(actor.organization_id)) as session:
            settlement = settlements.classify_purchase_settlement(
                session,
                actor=actor,
                purchase_order_id=body.purchase_order_id,
                settlement_channel=(
                    body.settlement_channel.value if body.settlement_channel is not None else None
                ),
                payment_status=(
                    body.payment_status.value if body.payment_status is not None else None
                ),
                note=body.note,
            )
            return SettlementClassificationResponse(
                id=settlement.id,
                purchase_order_id=settlement.purchase_order_id,
                settlement_channel=SettlementChannelEnum(settlement.settlement_channel),
                classification_source=settlement.classification_source,
                payment_status=PaymentStatusEnum(settlement.payment_status),
                override_note=settlement.override_note,
                updated_at=settlement.updated_at,
            )

    @app.post(
        "/api/v1/anomalies/review",
        response_model=AnomalyReviewResponse,
        responses={401: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    def review_anomaly(
        body: ReviewAnomalyApiRequest,
        x_internal_api_key: str | None = Header(default=None),
    ) -> AnomalyReviewResponse | JSONResponse:
        if not cfg.telegram_webhook_secret:
            return _error(503, ParchiError("Internal API key is not configured"))
        if not hmac.compare_digest(x_internal_api_key or "", cfg.telegram_webhook_secret):
            return _error(401, AuthorizationError("Invalid internal API key"))
        actor = authorize_internal(
            x_internal_api_key, body.telegram_user_id, "review_landed_cost_anomaly"
        )
        with org_session(get_engine(), str(actor.organization_id)) as session:
            outlet = landed_cost.outlet_for_anomaly_session(session, actor, body.outlet_id)
            if body.anomaly_id_prefix:
                evidence = landed_cost.review_anomaly_by_prefix(
                    session,
                    actor=actor,
                    outlet=outlet,
                    prefix=body.anomaly_id_prefix.lower(),
                    note=body.note,
                )
            else:
                evidence = landed_cost.review_latest_anomaly(
                    session, actor=actor, outlet=outlet, note=body.note
                )
            return AnomalyReviewResponse(
                id=evidence.id,
                observation_id=evidence.observation_id,
                anomaly_status=evidence.anomaly_status,
                review_status=evidence.review_status,
                baseline_version=evidence.baseline_version,
                reviewed_at=evidence.reviewed_at,
                review_note=evidence.review_note,
            )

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
