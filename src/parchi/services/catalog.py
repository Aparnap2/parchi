"""Repository loaders that adapt PostgreSQL rows into deterministic tool records."""

from __future__ import annotations

import uuid
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from parchi.db.models import (
    Sku,
    SkuAlias,
    SkuPack,
    VendorRateCard,
    VendorRateCardLine,
)
from parchi.domain.records import (
    AliasRecord,
    PackRecord,
    RateCardLineRecord,
    RateCardRecord,
    SkuRecord,
)
from parchi.tools.resolve_sku_alias import SkuCatalog, normalize_text


def load_sku_catalog(session: Session, organization_id: uuid.UUID) -> SkuCatalog:
    skus = (
        session.execute(
            select(Sku).where(Sku.organization_id == organization_id).order_by(Sku.sku_code)
        )
        .scalars()
        .all()
    )
    packs = (
        session.execute(
            select(SkuPack)
            .where(SkuPack.organization_id == organization_id)
            .order_by(SkuPack.pack_label)
        )
        .scalars()
        .all()
    )
    aliases = (
        session.execute(
            select(SkuAlias)
            .where(SkuAlias.organization_id == organization_id)
            .order_by(SkuAlias.alias_text)
        )
        .scalars()
        .all()
    )
    return SkuCatalog(
        skus=tuple(
            SkuRecord(
                id=str(sku.id),
                sku_code=sku.sku_code,
                canonical_name=sku.canonical_name,
                category=sku.category,
                base_unit=sku.base_unit,
                default_gst_rate_bps=sku.default_gst_rate_bps,
                is_active=sku.is_active,
            )
            for sku in skus
        ),
        packs=tuple(
            PackRecord(
                id=str(pack.id),
                sku_id=str(pack.sku_id),
                pack_label=pack.pack_label,
                purchase_unit=pack.purchase_unit,
                base_quantity=Decimal(pack.base_quantity),
                base_unit=pack.base_unit,
                is_active=pack.is_active,
            )
            for pack in packs
        ),
        aliases=tuple(
            AliasRecord(
                sku_id=str(alias.sku_id),
                alias_text=alias.alias_text,
                language=alias.language,
                approved=alias.approved_by is not None,
            )
            for alias in aliases
        ),
    )


def load_rate_cards(session: Session, organization_id: uuid.UUID) -> list[RateCardRecord]:
    cards = (
        session.execute(
            select(VendorRateCard)
            .where(VendorRateCard.organization_id == organization_id)
            .order_by(VendorRateCard.vendor_id, VendorRateCard.effective_from)
        )
        .scalars()
        .all()
    )
    card_ids = [card.id for card in cards]
    lines_by_card: dict[uuid.UUID, list[VendorRateCardLine]] = defaultdict(list)
    packs_by_id: dict[uuid.UUID, SkuPack] = {}
    if card_ids:
        lines = (
            session.execute(
                select(VendorRateCardLine).where(VendorRateCardLine.rate_card_id.in_(card_ids))
            )
            .scalars()
            .all()
        )
        pack_ids = {line.pack_id for line in lines}
        if pack_ids:
            packs = session.execute(select(SkuPack).where(SkuPack.id.in_(pack_ids))).scalars().all()
            packs_by_id = {pack.id: pack for pack in packs}
        for line in lines:
            lines_by_card[line.rate_card_id].append(line)

    records: list[RateCardRecord] = []
    for card in cards:
        records.append(
            RateCardRecord(
                id=str(card.id),
                vendor_id=str(card.vendor_id),
                vendor_name=card.vendor.vendor_name
                if card.vendor is not None
                else str(card.vendor_id),
                vendor_state_code=card.vendor.state_code if card.vendor is not None else None,
                outlet_id=str(card.outlet_id) if card.outlet_id is not None else None,
                effective_from=card.effective_from,
                effective_until=card.effective_until,
                observed_at=card.observed_at,
                source=card.source,
                minimum_order_paise=card.minimum_order_paise,
                free_delivery_paise=card.free_delivery_paise,
                delivery_fee_paise=card.delivery_fee_paise,
                lines=tuple(
                    RateCardLineRecord(
                        sku_id=str(line.sku_id),
                        pack_id=str(line.pack_id),
                        unit_price_paise=line.unit_price_paise,
                        gst_rate_bps=line.gst_rate_bps,
                        price_includes_tax=line.price_includes_tax,
                        itc_status=line.itc_status,
                        available_quantity=(
                            Decimal(line.available_quantity)
                            if line.available_quantity is not None
                            else None
                        ),
                        valid_until=line.valid_until,
                        pack_label=packs_by_id[line.pack_id].pack_label
                        if line.pack_id in packs_by_id
                        else "",
                        pack_base_quantity=Decimal(packs_by_id[line.pack_id].base_quantity)
                        if line.pack_id in packs_by_id
                        else Decimal(0),
                        pack_base_unit=packs_by_id[line.pack_id].base_unit
                        if line.pack_id in packs_by_id
                        else "",
                    )
                    for line in lines_by_card.get(card.id, [])
                ),
            )
        )
    return records


def normalized_alias(text: str) -> str:
    return normalize_text(text)
