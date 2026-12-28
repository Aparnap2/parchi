"""SQLAlchemy 2 models for the parchi procurement database (PRD §7).

Every tenant-owned table carries ``organization_id`` and is protected by
PostgreSQL Row Level Security (enabled and forced in migration 0002). Money is
stored as BIGINT paise; quantities as NUMERIC(18,6); timestamps as TIMESTAMPTZ.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from parchi.db.base import Base


def new_id() -> uuid.UUID:
    return uuid.uuid4()


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class OrgMixin(TimestampMixin):
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_id)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )


# ---------------------------------------------------------------------------
# Organizations, outlets, users, Telegram routing
# ---------------------------------------------------------------------------


class Organization(TimestampMixin, Base):
    __tablename__ = "organizations"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    default_timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Asia/Kolkata"
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    business_day_cutoff: Mapped[str] = mapped_column(String(5), nullable=False, default="03:00")
    restaurant_tax_profile: Mapped[str] = mapped_column(
        String(64), nullable=False, default="restaurant_5_no_itc"
    )


class Outlet(OrgMixin, Base):
    __tablename__ = "outlets"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_outlets_org_name"),)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    state_code: Mapped[str | None] = mapped_column(String(8))
    gstin: Mapped[str | None] = mapped_column(String(32))
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Kolkata")
    business_day_cutoff: Mapped[str] = mapped_column(String(5), nullable=False, default="03:00")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_id)
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    telegram_username: Mapped[str | None] = mapped_column(String(128))
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)


class OrganizationMembership(OrgMixin, Base):
    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_membership_org_user"),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class TelegramChat(OrgMixin, Base):
    __tablename__ = "telegram_chats"
    __table_args__ = (
        UniqueConstraint("organization_id", "telegram_chat_id", name="uq_telegram_chat"),
    )
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    chat_type: Mapped[str] = mapped_column(String(32), nullable=False, default="supergroup")
    is_bound: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class TelegramTopic(OrgMixin, Base):
    __tablename__ = "telegram_topics"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "telegram_chat_id",
            "message_thread_id",
            name="uq_telegram_topic",
        ),
    )
    outlet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False
    )
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    workflow_type: Mapped[str] = mapped_column(String(32), nullable=False)
    message_thread_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    topic_name: Mapped[str] = mapped_column(String(200), nullable=False)


# ---------------------------------------------------------------------------
# SKU master
# ---------------------------------------------------------------------------


class Sku(OrgMixin, Base):
    __tablename__ = "skus"
    __table_args__ = (UniqueConstraint("organization_id", "sku_code", name="uq_skus_org_code"),)
    sku_code: Mapped[str] = mapped_column(String(64), nullable=False)
    canonical_name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str | None] = mapped_column(String(100))
    base_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    hsn_code: Mapped[str | None] = mapped_column(String(16))
    default_gst_rate_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class SkuPack(OrgMixin, Base):
    __tablename__ = "sku_packs"
    __table_args__ = (
        UniqueConstraint("organization_id", "sku_id", "pack_label", name="uq_sku_pack_label"),
    )
    sku_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skus.id", ondelete="CASCADE"), nullable=False
    )
    pack_label: Mapped[str] = mapped_column(String(120), nullable=False)
    purchase_unit: Mapped[str] = mapped_column(String(64), nullable=False)
    base_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    base_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class SkuAlias(OrgMixin, Base):
    __tablename__ = "sku_aliases"
    __table_args__ = (
        Index("ix_sku_aliases_org_normalized", "organization_id", "normalized_alias"),
    )
    sku_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skus.id", ondelete="CASCADE"), nullable=False
    )
    alias_text: Mapped[str] = mapped_column(String(200), nullable=False)
    normalized_alias: Mapped[str] = mapped_column(String(200), nullable=False)
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="seed")
    confidence: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False, default=Decimal("1"))
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )


# ---------------------------------------------------------------------------
# Vendors and rate cards
# ---------------------------------------------------------------------------


class Vendor(OrgMixin, Base):
    __tablename__ = "vendors"
    __table_args__ = (
        UniqueConstraint("organization_id", "vendor_name", name="uq_vendors_org_name"),
        CheckConstraint(
            "default_settlement_channel IN "
            "('direct_bank','cash','upi','aggregator_payout_offset','vendor_credit','unknown')",
            name="ck_vendors_default_settlement_channel",
        ),
    )
    vendor_name: Mapped[str] = mapped_column(String(200), nullable=False)
    contact_name: Mapped[str | None] = mapped_column(String(200))
    phone_number: Mapped[str | None] = mapped_column(String(32))
    gstin: Mapped[str | None] = mapped_column(String(32))
    state_code: Mapped[str | None] = mapped_column(String(8))
    vendor_type: Mapped[str] = mapped_column(String(32), nullable=False, default="local")
    default_settlement_channel: Mapped[str] = mapped_column(
        String(32), nullable=False, default="unknown", server_default=text("'unknown'")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class VendorRateCard(OrgMixin, Base):
    __tablename__ = "vendor_rate_cards"
    __table_args__ = (Index("ix_rate_cards_org_vendor", "organization_id", "vendor_id"),)
    vendor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vendors.id", ondelete="CASCADE"), nullable=False
    )
    outlet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id", ondelete="CASCADE")
    )
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_until: Mapped[date | None] = mapped_column(Date)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="fixture")
    minimum_order_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    free_delivery_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    delivery_fee_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    freshness_status: Mapped[str] = mapped_column(String(32), nullable=False, default="fresh")
    vendor: Mapped[Vendor | None] = relationship("Vendor")


class VendorRateCardLine(OrgMixin, Base):
    __tablename__ = "vendor_rate_card_lines"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "rate_card_id", "sku_id", "pack_id", name="uq_rate_card_line"
        ),
    )
    rate_card_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("vendor_rate_cards.id", ondelete="CASCADE"),
        nullable=False,
    )
    sku_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skus.id", ondelete="CASCADE"), nullable=False
    )
    pack_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sku_packs.id", ondelete="CASCADE"), nullable=False
    )
    unit_price_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    gst_rate_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    price_includes_tax: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    itc_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    available_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    valid_until: Mapped[date | None] = mapped_column(Date)


# ---------------------------------------------------------------------------
# Indents
# ---------------------------------------------------------------------------


class Indent(OrgMixin, Base):
    __tablename__ = "indents"
    __table_args__ = (UniqueConstraint("organization_id", "outlet_id", "id"),)
    outlet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False
    )
    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="COLLECTING")
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class IndentLine(OrgMixin, Base):
    __tablename__ = "indent_lines"
    __table_args__ = (UniqueConstraint("indent_id", "line_sequence", name="uq_indent_line_seq"),)
    indent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("indents.id", ondelete="CASCADE"), nullable=False
    )
    line_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    sku_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("skus.id"))
    requested_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    requested_unit: Mapped[str | None] = mapped_column(String(32))
    resolved_base_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 6))
    pack_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sku_packs.id")
    )
    resolution_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    clarification_question: Mapped[str | None] = mapped_column(Text)
    candidates_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )


class IndentRevision(OrgMixin, Base):
    __tablename__ = "indent_revisions"
    __table_args__ = (UniqueConstraint("indent_id", "version", name="uq_indent_revision_version"),)
    indent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("indents.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    revision_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    changed_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    change_reason: Mapped[str] = mapped_column(String(200), nullable=False, default="initial")


# ---------------------------------------------------------------------------
# Purchase orders, approvals, drafts
# ---------------------------------------------------------------------------


class PurchaseOrder(OrgMixin, Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (
        UniqueConstraint("organization_id", "po_number", name="uq_po_number"),
        Index("ix_po_org_outlet_state", "organization_id", "outlet_id", "state"),
    )
    outlet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False
    )
    vendor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vendors.id"), nullable=False
    )
    indent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("indents.id")
    )
    po_number: Mapped[str] = mapped_column(String(64), nullable=False)
    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    delivery_date: Mapped[date] = mapped_column(Date, nullable=False)
    delivery_slot: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    approved_version: Mapped[int | None] = mapped_column(Integer)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    gross_cash_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    economic_cost_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    delivery_fee_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PurchaseOrderLine(OrgMixin, Base):
    __tablename__ = "purchase_order_lines"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "sku_id", "pack_id", name="uq_po_line"),
    )
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False
    )
    sku_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skus.id"), nullable=False
    )
    pack_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sku_packs.id"), nullable=False
    )
    requested_base_qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    ordered_pack_count: Mapped[int] = mapped_column(Integer, nullable=False)
    ordered_base_qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    unit_rate_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    taxable_value_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    gst_rate_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    itc_status: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    line_total_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)


class PurchaseSettlement(OrgMixin, Base):
    """Per-purchase settlement classification kept independent of value/GST/payment."""

    __tablename__ = "purchase_settlements"
    __table_args__ = (
        UniqueConstraint("organization_id", "purchase_order_id", name="uq_purchase_settlement_po"),
        CheckConstraint(
            "settlement_channel IN "
            "('direct_bank','cash','upi','aggregator_payout_offset','vendor_credit','unknown')",
            name="ck_purchase_settlement_channel",
        ),
        CheckConstraint(
            "classification_source IN ('vendor_default','per_purchase_override','default_unknown')",
            name="ck_purchase_settlement_source",
        ),
        CheckConstraint(
            "payment_status IN ('unpaid','partially_paid','paid','unknown')",
            name="ck_purchase_settlement_payment_status",
        ),
        Index("ix_purchase_settlements_org_po", "organization_id", "purchase_order_id"),
    )
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("purchase_orders.id", ondelete="CASCADE"),
        nullable=False,
    )
    settlement_channel: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    classification_source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="default_unknown"
    )
    payment_status: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    override_note: Mapped[str | None] = mapped_column(Text)
    classified_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PurchaseOrderVersion(OrgMixin, Base):
    """Immutable snapshot of every PO version (EC-19 approved snapshot retained)."""

    __tablename__ = "purchase_order_versions"
    __table_args__ = (UniqueConstraint("purchase_order_id", "version", name="uq_po_version"),)
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    change_reason: Mapped[str] = mapped_column(String(200), nullable=False, default="created")


class OrderApproval(OrgMixin, Base):
    __tablename__ = "order_approvals"
    __table_args__ = (
        UniqueConstraint(
            "purchase_order_id", "entity_version", "approval_action", name="uq_po_approval"
        ),
    )
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False
    )
    entity_version: Mapped[int] = mapped_column(Integer, nullable=False)
    approved_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    telegram_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    approval_action: Mapped[str] = mapped_column(String(32), nullable=False)
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    callback_token_hash: Mapped[str | None] = mapped_column(String(64))


class VendorMessageDraft(OrgMixin, Base):
    __tablename__ = "vendor_message_drafts"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "entity_id", "purpose", "entity_version", name="uq_draft"
        ),
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_version: Mapped[int] = mapped_column(Integer, nullable=False)
    locale: Mapped[str] = mapped_column(String(16), nullable=False, default="en")
    style: Mapped[str] = mapped_column(String(16), nullable=False, default="concise")
    telegram_text: Mapped[str] = mapped_column(Text, nullable=False)
    copy_text_value: Mapped[str] = mapped_column(String(256), nullable=False)
    approved_version: Mapped[int] = mapped_column(Integer, nullable=False)
    approved_actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_state: Mapped[str] = mapped_column(String(32), nullable=False)
    rendered_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )


# ---------------------------------------------------------------------------
# Deliveries, challans, OCR jobs
# ---------------------------------------------------------------------------


class Delivery(OrgMixin, Base):
    __tablename__ = "deliveries"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "delivery_sequence", name="uq_delivery_sequence"),
    )
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False
    )
    vendor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vendors.id"), nullable=False
    )
    delivery_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    delivery_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_final_delivery: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="CREATED")


class Challan(OrgMixin, Base):
    __tablename__ = "challans"
    __table_args__ = (
        UniqueConstraint("organization_id", "document_sha256", name="uq_challan_document_sha"),
    )
    delivery_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("deliveries.id", ondelete="CASCADE"), nullable=False
    )
    challan_reference: Mapped[str | None] = mapped_column(String(128))
    invoice_reference: Mapped[str | None] = mapped_column(String(128))
    document_storage_key: Mapped[str] = mapped_column(String(400), nullable=False)
    document_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    uploaded_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class DocumentAiJob(OrgMixin, Base):
    __tablename__ = "document_ai_jobs"
    __table_args__ = (
        UniqueConstraint("organization_id", "challan_id", "attempt_count", name="uq_ocr_attempt"),
    )
    challan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("challans.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="sarvam")
    provider_job_id: Mapped[str | None] = mapped_column(String(128))
    operation: Mapped[str] = mapped_column(String(16), nullable=False, default="extract")
    model: Mapped[str] = mapped_column(String(64), nullable=False, default="sarvam-vision-v1")
    job_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    normalized_result_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")
    error_code: Mapped[str | None] = mapped_column(String(64))


class MediaAsset(OrgMixin, Base):
    __tablename__ = "media_assets"
    storage_key: Mapped[str] = mapped_column(String(400), nullable=False, unique=True)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


class ChallanReconciliation(OrgMixin, Base):
    __tablename__ = "challan_reconciliations"
    __table_args__ = (UniqueConstraint("delivery_id", "version", name="uq_reconciliation_version"),)
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False
    )
    delivery_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("deliveries.id", ondelete="CASCADE"), nullable=False
    )
    challan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("challans.id")
    )
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING_CONFIRMATION")
    total_shortage_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_price_variance_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    owner_review_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="NOT_REQUIRED"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class ChallanReconciliationLine(OrgMixin, Base):
    __tablename__ = "challan_reconciliation_lines"
    reconciliation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("challan_reconciliations.id", ondelete="CASCADE"),
        nullable=False,
    )
    po_line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("purchase_order_lines.id", ondelete="CASCADE"),
        nullable=False,
    )
    ordered_base_qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    received_base_qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    cumulative_received_qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    remaining_qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    quantity_variance: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    ordered_rate_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    invoice_rate_paise: Mapped[int | None] = mapped_column(BigInteger)
    price_variance_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    gst_variance_bps: Mapped[int | None] = mapped_column(Integer)
    human_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    variance_types: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)


# ---------------------------------------------------------------------------
# Landed-cost observations and anomaly evidence (food-cost controls)
# ---------------------------------------------------------------------------


class LandedCostObservation(OrgMixin, Base):
    """Confirmed purchase/challan line normalized to a canonical landed unit cost."""

    __tablename__ = "landed_cost_observations"
    __table_args__ = (
        UniqueConstraint("organization_id", "source_ref", name="uq_landed_cost_observation_source"),
        CheckConstraint("pack_base_quantity > 0", name="ck_landed_obs_pack_qty_positive"),
        CheckConstraint("received_base_qty > 0", name="ck_landed_obs_received_qty_positive"),
        CheckConstraint("gst_rate_bps >= 0", name="ck_landed_obs_gst_non_negative"),
        CheckConstraint(
            "economic_landed_cost_paise >= 0", name="ck_landed_obs_economic_non_negative"
        ),
        CheckConstraint(
            "landed_cost_per_unit_paise >= 0", name="ck_landed_obs_unit_cost_non_negative"
        ),
        Index(
            "ix_landed_cost_obs_context",
            "organization_id",
            "sku_id",
            "canonical_unit",
            "outlet_id",
            "vendor_id",
            "observed_on",
        ),
    )
    outlet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False
    )
    vendor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vendors.id", ondelete="CASCADE"), nullable=False
    )
    sku_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skus.id", ondelete="CASCADE"), nullable=False
    )
    pack_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sku_packs.id", ondelete="CASCADE"), nullable=False
    )
    purchase_order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("purchase_orders.id", ondelete="CASCADE"), nullable=False
    )
    po_line_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("purchase_order_lines.id", ondelete="CASCADE"),
        nullable=False,
    )
    reconciliation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("challan_reconciliations.id", ondelete="CASCADE"),
        nullable=False,
    )
    reconciliation_version: Mapped[int] = mapped_column(Integer, nullable=False)
    challan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("challans.id", ondelete="SET NULL")
    )
    delivery_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("deliveries.id", ondelete="CASCADE"), nullable=False
    )
    observed_on: Mapped[date] = mapped_column(Date, nullable=False)
    canonical_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    pack_base_quantity: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    pack_base_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    received_base_qty: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    invoice_rate_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    taxable_value_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    gst_rate_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    itc_status: Mapped[str] = mapped_column(String(16), nullable=False)
    price_basis: Mapped[str] = mapped_column(
        String(48), nullable=False, default="invoice_tax_exclusive"
    )
    gst_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    recoverable_tax_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    economic_landed_cost_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    landed_cost_per_unit_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_ref: Mapped[str] = mapped_column(String(200), nullable=False)


class LandedCostAnomalyEvidence(OrgMixin, Base):
    """Persisted deterministic comparison result and review state per observation."""

    __tablename__ = "landed_cost_anomaly_evidence"
    __table_args__ = (
        UniqueConstraint("observation_id", name="uq_anomaly_evidence_observation"),
        CheckConstraint(
            "anomaly_status IN "
            "('normal','price_increase','price_decrease','suspicious_low_cost',"
            "'insufficient_data','incompatible_basis','pack_size_mismatch',"
            "'canonical_unit_mismatch')",
            name="ck_anomaly_evidence_status",
        ),
        CheckConstraint(
            "review_status IN ('NOT_REQUIRED','UNREVIEWED','REVIEWED')",
            name="ck_anomaly_evidence_review_status",
        ),
        CheckConstraint(
            "baseline_sample_count >= 0", name="ck_anomaly_evidence_sample_count_non_negative"
        ),
        Index("ix_anomaly_evidence_org_created", "organization_id", "created_at"),
    )
    observation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("landed_cost_observations.id", ondelete="CASCADE"),
        nullable=False,
    )
    outlet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False
    )
    vendor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vendors.id", ondelete="CASCADE"), nullable=False
    )
    sku_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skus.id", ondelete="CASCADE"), nullable=False
    )
    baseline_version: Mapped[str] = mapped_column(String(80), nullable=False)
    anomaly_status: Mapped[str] = mapped_column(String(48), nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False, default="NOT_REQUIRED")
    current_landed_cost_per_unit_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    baseline_median_paise: Mapped[int | None] = mapped_column(BigInteger)
    baseline_sample_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    absolute_change_paise: Mapped[int | None] = mapped_column(BigInteger)
    percentage_change_bps: Mapped[int | None] = mapped_column(Integer)
    threshold_percentage_bps: Mapped[int] = mapped_column(Integer, nullable=False)
    threshold_absolute_paise: Mapped[int | None] = mapped_column(BigInteger)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------------------
# Audit, callbacks, Telegram updates, outbox
# ---------------------------------------------------------------------------


class AuditEvent(OrgMixin, Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_org_entity", "organization_id", "entity_type", "entity_id"),)
    outlet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id")
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    actor_type: Mapped[str] = mapped_column(String(16), nullable=False, default="user")
    entity_type: Mapped[str] = mapped_column(String(48), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    entity_version: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    reason: Mapped[str | None] = mapped_column(Text)
    telegram_update_id: Mapped[int | None] = mapped_column(BigInteger)


class CallbackToken(OrgMixin, Base):
    __tablename__ = "callback_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    entity_version: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    allowed_role: Mapped[str] = mapped_column(String(32), nullable=False)
    allowed_user_ids: Mapped[list[int]] = mapped_column(JSONB, nullable=False, default=list)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )


class TelegramUpdate(Base):
    __tablename__ = "telegram_updates"
    __table_args__ = (UniqueConstraint("bot_id", "update_id", name="uq_telegram_update"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=new_id)
    bot_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    update_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    processing_status: Mapped[str] = mapped_column(String(16), nullable=False, default="received")
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OutboxMessage(OrgMixin, Base):
    __tablename__ = "outbox_messages"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_outbox_idempotency"),)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    telegram_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    message_thread_id: Mapped[int | None] = mapped_column(BigInteger)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    delivery_status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


# ---------------------------------------------------------------------------
# AI usage, tax settings, dish scenarios, export jobs
# ---------------------------------------------------------------------------


class LlmRequest(OrgMixin, Base):
    __tablename__ = "llm_requests"
    outlet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id")
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="sarvam")
    operation: Mapped[str] = mapped_column(String(48), nullable=False)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    estimated_cost_paise: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="success")


class OrganizationTaxSetting(OrgMixin, Base):
    __tablename__ = "organization_tax_settings"
    __table_args__ = (UniqueConstraint("organization_id", name="uq_org_tax_settings"),)
    tax_profile: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))


class DishCostScenario(OrgMixin, Base):
    __tablename__ = "dish_cost_scenarios"
    outlet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id"), nullable=False
    )
    dish_name: Mapped[str] = mapped_column(String(200), nullable=False)
    menu_price_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    menu_price_includes_tax: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    output_tax_rate_bps: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    ingredients_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    result_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )


class ExportJob(OrgMixin, Base):
    __tablename__ = "export_jobs"
    outlet_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outlets.id")
    )
    export_type: Mapped[str] = mapped_column(String(32), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="COMPLETED")
    storage_key: Mapped[str | None] = mapped_column(String(400))
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    payload_meta: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
