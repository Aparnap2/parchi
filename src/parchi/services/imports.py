"""Deterministic synthetic restaurant seed and CSV imports (examples/)."""

from __future__ import annotations

import csv
import json
import uuid as uuid_mod
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from parchi.db.models import (
    Organization,
    OrganizationMembership,
    Outlet,
    Sku,
    SkuAlias,
    SkuPack,
    TelegramChat,
    TelegramTopic,
    User,
    Vendor,
    VendorRateCard,
    VendorRateCardLine,
)
from parchi.domain.settlement import validate_settlement_channel
from parchi.errors import ValidationError
from parchi.tools.resolve_sku_alias import normalize_text


@dataclass(frozen=True)
class SeedResult:
    organization_id: str
    outlet_ids: dict[str, str]
    user_ids: dict[int, str]
    sku_ids: dict[str, str]
    pack_ids: dict[tuple[str, str], str]
    vendor_ids: dict[str, str]
    rate_card_ids: list[str]


def _require_mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValidationError(f"{name} must be an object")
    return value


def _require_list(value: Any, name: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValidationError(f"{name} must be an array")
    return value


def seed_restaurant(session: Session, payload: dict[str, Any]) -> SeedResult:
    """Upsert a synthetic restaurant dataset idempotently by natural keys."""
    org_raw = _require_mapping(payload.get("organization"), "organization")
    org_name = str(org_raw.get("name", "")).strip()
    if not org_name:
        raise ValidationError("organization.name is required")
    org = session.execute(
        select(Organization).where(Organization.name == org_name)
    ).scalar_one_or_none()
    if org is None:
        org = Organization(
            name=org_name,
            default_timezone=str(org_raw.get("default_timezone", "Asia/Kolkata")),
            currency=str(org_raw.get("currency", "INR")),
            business_day_cutoff=str(org_raw.get("business_day_cutoff", "03:00")),
            restaurant_tax_profile=str(
                org_raw.get("restaurant_tax_profile", "restaurant_5_no_itc")
            ),
        )
        session.add(org)
        session.flush()

    outlets_by_name: dict[str, Outlet] = {}
    for item in _require_list(payload.get("outlets", []), "outlets"):
        raw = _require_mapping(item, "outlet")
        name = str(raw.get("name", "")).strip()
        if not name:
            raise ValidationError("outlet.name is required")
        outlet = session.execute(
            select(Outlet).where(Outlet.organization_id == org.id, Outlet.name == name)
        ).scalar_one_or_none()
        if outlet is None:
            outlet = Outlet(
                organization_id=org.id,
                name=name,
                address=raw.get("address"),
                state_code=str(raw.get("state_code", "KA")),
                gstin=raw.get("gstin"),
                timezone=str(raw.get("timezone", org.default_timezone)),
                business_day_cutoff=str(raw.get("business_day_cutoff", org.business_day_cutoff)),
            )
            session.add(outlet)
            session.flush()
        outlets_by_name[name] = outlet
    if not outlets_by_name:
        raise ValidationError("At least one outlet is required")

    chat = session.execute(
        select(TelegramChat).where(
            TelegramChat.organization_id == org.id,
            TelegramChat.telegram_chat_id == int(payload.get("telegram_chat_id", -1000000000001)),
        )
    ).scalar_one_or_none()
    chat_id = int(payload.get("telegram_chat_id", -1000000000001))
    if chat is None:
        chat = TelegramChat(
            organization_id=org.id,
            telegram_chat_id=chat_id,
            chat_type="supergroup",
            is_bound=True,
        )
        session.add(chat)
        session.flush()
    for raw_topic in _require_list(payload.get("topics", []), "topics"):
        topic = _require_mapping(raw_topic, "topic")
        outlet = outlets_by_name[str(topic["outlet"])]
        thread_id = int(topic["message_thread_id"])
        existing_topic = session.execute(
            select(TelegramTopic).where(
                TelegramTopic.organization_id == org.id,
                TelegramTopic.telegram_chat_id == chat_id,
                TelegramTopic.message_thread_id == thread_id,
            )
        ).scalar_one_or_none()
        if existing_topic is None:
            session.add(
                TelegramTopic(
                    organization_id=org.id,
                    outlet_id=outlet.id,
                    telegram_chat_id=chat_id,
                    workflow_type=str(topic.get("workflow_type", "procurement")),
                    message_thread_id=thread_id,
                    topic_name=str(topic.get("topic_name", f"{outlet.name} procurement")),
                )
            )

    user_ids: dict[int, str] = {}
    owner_uuid: uuid_mod.UUID | None = None
    for item in _require_list(payload.get("users", []), "users"):
        raw = _require_mapping(item, "user")
        telegram_user_id = int(raw["telegram_user_id"])
        user = session.execute(
            select(User).where(User.telegram_user_id == telegram_user_id)
        ).scalar_one_or_none()
        if user is None:
            user = User(
                telegram_user_id=telegram_user_id,
                telegram_username=raw.get("telegram_username"),
                display_name=str(raw.get("display_name", f"User {telegram_user_id}")),
            )
            session.add(user)
            session.flush()
        role = str(raw.get("role", "owner"))
        membership = session.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == org.id,
                OrganizationMembership.user_id == user.id,
            )
        ).scalar_one_or_none()
        if membership is None:
            session.add(
                OrganizationMembership(
                    organization_id=org.id,
                    user_id=user.id,
                    role=role,
                    is_active=True,
                )
            )
        else:
            membership.role = role
            membership.is_active = True
        user_ids[telegram_user_id] = str(user.id)
        if role == "owner" and owner_uuid is None:
            owner_uuid = user.id
    session.flush()

    sku_ids: dict[str, str] = {}
    pack_ids: dict[tuple[str, str], str] = {}
    sku_rows: dict[str, Sku] = {}
    for item in _require_list(payload.get("skus", []), "skus"):
        raw = _require_mapping(item, "sku")
        sku_code = str(raw.get("sku_code", "")).strip().upper()
        if not sku_code:
            raise ValidationError("sku.sku_code is required")
        sku = session.execute(
            select(Sku).where(Sku.organization_id == org.id, Sku.sku_code == sku_code)
        ).scalar_one_or_none()
        if sku is None:
            sku = Sku(
                organization_id=org.id,
                sku_code=sku_code,
                canonical_name=str(raw["canonical_name"]),
                category=raw.get("category"),
                base_unit=str(raw.get("base_unit", "g")),
                hsn_code=raw.get("hsn_code"),
                default_gst_rate_bps=int(raw.get("default_gst_rate_bps", 0)),
                is_active=bool(raw.get("is_active", True)),
            )
            session.add(sku)
            session.flush()
        sku_ids[sku_code] = str(sku.id)
        sku_rows[sku_code] = sku
        for pack_raw in _require_list(raw.get("packs", []), f"pack {sku_code}"):
            pack_item = _require_mapping(pack_raw, "pack")
            label = str(pack_item["pack_label"])
            pack = session.execute(
                select(SkuPack).where(
                    SkuPack.organization_id == org.id,
                    SkuPack.sku_id == sku.id,
                    SkuPack.pack_label == label,
                )
            ).scalar_one_or_none()
            if pack is None:
                pack = SkuPack(
                    organization_id=org.id,
                    sku_id=sku.id,
                    pack_label=label,
                    purchase_unit=str(pack_item.get("purchase_unit", "pack")),
                    base_quantity=Decimal(str(pack_item["base_quantity"])),
                    base_unit=str(pack_item.get("base_unit", sku.base_unit)),
                    is_active=True,
                )
                session.add(pack)
                session.flush()
            pack_ids[(sku_code, label)] = str(pack.id)
        for alias in _require_list(raw.get("aliases", []), f"aliases {sku_code}"):
            alias_text = str(alias).strip()
            if not alias_text:
                continue
            existing_alias = session.execute(
                select(SkuAlias).where(
                    SkuAlias.organization_id == org.id,
                    SkuAlias.sku_id == sku.id,
                    SkuAlias.alias_text == alias_text,
                )
            ).scalar_one_or_none()
            if existing_alias is None:
                session.add(
                    SkuAlias(
                        organization_id=org.id,
                        sku_id=sku.id,
                        alias_text=alias_text,
                        normalized_alias=normalize_text(alias_text),
                        language="mixed",
                        source="seed_owner",
                        confidence=Decimal("1"),
                        approved_by=owner_uuid,
                    )
                )
    session.flush()

    vendor_ids: dict[str, str] = {}
    vendors_by_name: dict[str, Vendor] = {}
    for item in _require_list(payload.get("vendors", []), "vendors"):
        raw = _require_mapping(item, "vendor")
        name = str(raw.get("vendor_name") or raw.get("name") or "").strip()
        if not name:
            raise ValidationError("vendor name is required")
        vendor = session.execute(
            select(Vendor).where(Vendor.organization_id == org.id, Vendor.vendor_name == name)
        ).scalar_one_or_none()
        channel_raw = raw.get("default_settlement_channel")
        channel = (
            validate_settlement_channel(str(channel_raw)) if channel_raw is not None else "unknown"
        )
        if vendor is None:
            vendor = Vendor(
                organization_id=org.id,
                vendor_name=name,
                contact_name=raw.get("contact_name"),
                phone_number=raw.get("phone_number"),
                gstin=raw.get("gstin"),
                state_code=str(raw.get("state_code", "KA")),
                vendor_type=str(raw.get("vendor_type", "local")),
                default_settlement_channel=channel,
                is_active=True,
            )
            session.add(vendor)
            session.flush()
        elif channel_raw is not None:
            vendor.default_settlement_channel = channel
        vendor_ids[name] = str(vendor.id)
        vendors_by_name[name] = vendor

    rate_card_ids: list[str] = []
    for item in _require_list(payload.get("rate_cards", []), "rate_cards"):
        raw = _require_mapping(item, "rate_card")
        vendor = vendors_by_name[str(raw["vendor"])]
        outlet = outlets_by_name.get(str(raw.get("outlet", "")))
        effective_from = date.fromisoformat(str(raw["effective_from"]))
        observed_raw = str(raw.get("observed_at") or f"{effective_from.isoformat()}T08:00:00+05:30")
        observed_at = datetime.fromisoformat(observed_raw)
        existing_card = session.execute(
            select(VendorRateCard).where(
                VendorRateCard.organization_id == org.id,
                VendorRateCard.vendor_id == vendor.id,
                VendorRateCard.effective_from == effective_from,
                VendorRateCard.outlet_id == (outlet.id if outlet else None),
            )
        ).scalar_one_or_none()
        if existing_card is None:
            existing_card = VendorRateCard(
                organization_id=org.id,
                vendor_id=vendor.id,
                outlet_id=outlet.id if outlet else None,
                effective_from=effective_from,
                effective_until=(
                    date.fromisoformat(str(raw["effective_until"]))
                    if raw.get("effective_until")
                    else None
                ),
                observed_at=observed_at,
                source=str(raw.get("source", "fixture")),
                minimum_order_paise=int(raw.get("minimum_order_paise", 0)),
                free_delivery_paise=int(raw.get("free_delivery_paise", 0)),
                delivery_fee_paise=int(raw.get("delivery_fee_paise", 0)),
            )
            session.add(existing_card)
            session.flush()
        for line_raw in _require_list(raw.get("lines", []), "rate_card.lines"):
            line = _require_mapping(line_raw, "rate_card_line")
            sku_code = str(line["sku_code"]).upper()
            pack_label = str(line["pack_label"])
            sku = sku_rows[sku_code]
            pack_id = pack_ids[(sku_code, pack_label)]
            existing_line = session.execute(
                select(VendorRateCardLine).where(
                    VendorRateCardLine.organization_id == org.id,
                    VendorRateCardLine.rate_card_id == existing_card.id,
                    VendorRateCardLine.sku_id == sku.id,
                    VendorRateCardLine.pack_id == pack_id,
                )
            ).scalar_one_or_none()
            if existing_line is None:
                session.add(
                    VendorRateCardLine(
                        organization_id=org.id,
                        rate_card_id=existing_card.id,
                        sku_id=sku.id,
                        pack_id=pack_id,
                        unit_price_paise=int(line["unit_price_paise"]),
                        gst_rate_bps=int(line.get("gst_rate_bps", sku.default_gst_rate_bps)),
                        price_includes_tax=bool(line.get("price_includes_tax", False)),
                        itc_status=str(line.get("itc_status", "unknown")),
                        available_quantity=(
                            Decimal(str(line["available_quantity"]))
                            if line.get("available_quantity") is not None
                            else None
                        ),
                        valid_until=(
                            date.fromisoformat(str(line["valid_until"]))
                            if line.get("valid_until")
                            else None
                        ),
                    )
                )
        rate_card_ids.append(str(existing_card.id))
    session.flush()
    return SeedResult(
        organization_id=str(org.id),
        outlet_ids={name: str(outlet.id) for name, outlet in outlets_by_name.items()},
        user_ids=user_ids,
        sku_ids=sku_ids,
        pack_ids=pack_ids,
        vendor_ids=vendor_ids,
        rate_card_ids=rate_card_ids,
    )


def seed_from_json_file(session: Session, path: Path) -> SeedResult:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return seed_restaurant(session, _require_mapping(payload, "seed"))


def import_sku_catalog_csv(session: Session, *, organization_id: str, path: Path) -> int:
    """Import SKU catalog CSV with code, name, category, unit and pack columns."""
    org_id = uuid_mod.UUID(organization_id)
    org = session.get(Organization, org_id)
    if org is None:
        raise ValidationError("Organization not found")
    count = 0
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            sku_code = (row.get("sku_code") or "").strip().upper()
            if not sku_code:
                raise ValidationError("sku_code is required")
            existing = session.execute(
                select(Sku).where(Sku.organization_id == org_id, Sku.sku_code == sku_code)
            ).scalar_one_or_none()
            if existing is None:
                existing = Sku(
                    organization_id=org_id,
                    sku_code=sku_code,
                    canonical_name=str(row["canonical_name"]).strip(),
                    category=row.get("category"),
                    base_unit=str(row.get("base_unit") or "g"),
                    default_gst_rate_bps=int(row.get("default_gst_rate_bps") or 0),
                )
                session.add(existing)
                session.flush()
            pack_label = (row.get("pack_label") or "").strip()
            if pack_label:
                pack = session.execute(
                    select(SkuPack).where(
                        SkuPack.organization_id == org_id,
                        SkuPack.sku_id == existing.id,
                        SkuPack.pack_label == pack_label,
                    )
                ).scalar_one_or_none()
                if pack is None:
                    session.add(
                        SkuPack(
                            organization_id=org_id,
                            sku_id=existing.id,
                            pack_label=pack_label,
                            purchase_unit=str(row.get("purchase_unit") or "pack"),
                            base_quantity=Decimal(str(row.get("base_quantity") or "1")),
                            base_unit=str(row.get("base_unit") or existing.base_unit),
                        )
                    )
            count += 1
    session.flush()
    return count


def import_vendor_rate_card_csv(
    session: Session,
    *,
    organization_id: str,
    outlet_id: str,
    vendor_id: str,
    path: Path,
) -> int:
    """Import a vendor rate card CSV for an existing outlet and vendor."""
    org_id = uuid_mod.UUID(organization_id)
    vendor = session.get(Vendor, uuid_mod.UUID(vendor_id))
    outlet = session.get(Outlet, uuid_mod.UUID(outlet_id))
    if vendor is None or vendor.organization_id != org_id:
        raise ValidationError("Vendor not found in organization")
    if outlet is None or outlet.organization_id != org_id:
        raise ValidationError("Outlet not found in organization")
    count = 0
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            sku = session.execute(
                select(Sku).where(
                    Sku.organization_id == org_id,
                    Sku.sku_code == (row.get("sku_code") or "").strip().upper(),
                )
            ).scalar_one_or_none()
            if sku is None:
                raise ValidationError(f"Unknown SKU in rate card CSV: {row.get('sku_code')!r}")
            pack = session.execute(
                select(SkuPack).where(
                    SkuPack.organization_id == org_id,
                    SkuPack.sku_id == sku.id,
                    SkuPack.pack_label == (row.get("pack_label") or "").strip(),
                )
            ).scalar_one_or_none()
            if pack is None:
                raise ValidationError(f"Unknown pack in rate card CSV: {row.get('pack_label')!r}")
            effective_from = date.fromisoformat(str(row["effective_from"]))
            card = session.execute(
                select(VendorRateCard).where(
                    VendorRateCard.organization_id == org_id,
                    VendorRateCard.vendor_id == vendor.id,
                    VendorRateCard.outlet_id == outlet.id,
                    VendorRateCard.effective_from == effective_from,
                )
            ).scalar_one_or_none()
            if card is None:
                card = VendorRateCard(
                    organization_id=org_id,
                    vendor_id=vendor.id,
                    outlet_id=outlet.id,
                    effective_from=effective_from,
                    observed_at=datetime.fromisoformat(
                        str(
                            row.get("observed_at") or f"{effective_from.isoformat()}T08:00:00+05:30"
                        )
                    ),
                    source=str(row.get("source") or "csv_import"),
                    minimum_order_paise=int(row.get("minimum_order_paise") or 0),
                    free_delivery_paise=int(row.get("free_delivery_paise") or 0),
                    delivery_fee_paise=int(row.get("delivery_fee_paise") or 0),
                )
                session.add(card)
                session.flush()
            existing_line = session.execute(
                select(VendorRateCardLine).where(
                    VendorRateCardLine.organization_id == org_id,
                    VendorRateCardLine.rate_card_id == card.id,
                    VendorRateCardLine.sku_id == sku.id,
                    VendorRateCardLine.pack_id == pack.id,
                )
            ).scalar_one_or_none()
            if existing_line is None:
                session.add(
                    VendorRateCardLine(
                        organization_id=org_id,
                        rate_card_id=card.id,
                        sku_id=sku.id,
                        pack_id=pack.id,
                        unit_price_paise=int(row["unit_price_paise"]),
                        gst_rate_bps=int(row.get("gst_rate_bps") or 0),
                        price_includes_tax=(
                            str(row.get("price_includes_tax") or "false").lower() == "true"
                        ),
                        itc_status=str(row.get("itc_status") or "unknown"),
                    )
                )
            count += 1
    session.flush()
    return count
