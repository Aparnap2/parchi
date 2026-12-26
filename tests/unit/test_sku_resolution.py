from __future__ import annotations

from decimal import Decimal

from parchi.domain.records import AliasRecord, PackRecord, SkuRecord
from parchi.tools.resolve_sku_alias import SkuCatalog, resolve_sku_alias
from parchi.tools.schemas import ResolveSkuAliasInput, RequestedQuantity


def _catalog() -> SkuCatalog:
    skus = (
        SkuRecord("sku_onion", "SKU_ONION", "Onion", "vegetables", "g", 0),
        SkuRecord("sku_potato", "SKU_POTATO", "Potato", "vegetables", "g", 0),
        SkuRecord("sku_oil", "SKU_OIL", "Refined Oil", "oil", "ml", 500),
        SkuRecord("sku_paneer", "SKU_PANEER", "Paneer", "dairy", "g", 0),
        SkuRecord("sku_coriander", "SKU_CORIANDER", "Coriander Leaves", "vegetables", "each", 0),
        SkuRecord("sku_inactive", "SKU_OLD", "Old Onion", "vegetables", "g", 0, is_active=False),
    )
    packs = (
        PackRecord("pack_onion_1kg", "sku_onion", "1 kg", "kg", Decimal("1000"), "g"),
        PackRecord("pack_potato_1kg", "sku_potato", "1 kg", "kg", Decimal("1000"), "g"),
        PackRecord("pack_oil_5l", "sku_oil", "5 L Jar", "jar", Decimal("5000"), "ml"),
        PackRecord("pack_oil_15l", "sku_oil", "15 L Tin", "tin", Decimal("15000"), "ml"),
        PackRecord("pack_paneer_1kg", "sku_paneer", "1 kg", "kg", Decimal("1000"), "g"),
        PackRecord(
            "pack_coriander_bundle", "sku_coriander", "Bundle", "bundle", Decimal("1"), "each"
        ),
    )
    aliases = (
        AliasRecord("sku_onion", "piyaj", "hi_en", approved=True),
        AliasRecord("sku_potato", "alu", "hi_en", approved=True),
        AliasRecord("sku_oil", "refined oil", "hi_en", approved=True),
        AliasRecord("sku_coriander", "dhaniya", "hi_en", approved=True),
        AliasRecord("sku_onion", "kanda", "mixed", approved=False),
    )
    return SkuCatalog(skus=skus, packs=packs, aliases=aliases)


def test_exact_approved_alias_single_pack_resolves(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="Piyaj", language="hi_en"), _catalog(), units_registry
    )
    assert out.status == "resolved"
    assert out.selected is not None
    assert out.selected.sku_id == "sku_onion"
    assert out.selected.pack_id == "pack_onion_1kg"
    assert out.clarification_question is None


def test_multiple_packs_require_clarification(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(
            query_text="refined oil",
            language="hi_en",
            requested_quantity=RequestedQuantity(value=5, unit="l"),
        ),
        _catalog(),
        units_registry,
    )
    assert out.status == "ambiguous_pack"
    assert out.selected is None
    assert {c.pack_id for c in out.candidates} == {"pack_oil_5l", "pack_oil_15l"}
    assert out.clarification_question == "Did you mean the 5 L Jar or 15 L Tin for Refined Oil?"


def test_pack_hint_resolves_explicit_pack(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="refined oil", language="hi_en", pack_hint="15 L tin"),
        _catalog(),
        units_registry,
    )
    assert out.status == "resolved"
    assert out.selected is not None
    assert out.selected.pack_id == "pack_oil_15l"


def test_pack_hint_jar_matches_only_jar(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="refined oil", language="hi_en", pack_hint="jar"),
        _catalog(),
        units_registry,
    )
    assert out.status == "resolved"
    assert out.selected is not None and out.selected.pack_id == "pack_oil_5l"


def test_unmatched_pack_hint_stays_ambiguous(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="refined oil", language="hi_en", pack_hint="20 L"),
        _catalog(),
        units_registry,
    )
    assert out.status == "ambiguous_pack"
    assert out.selected is None
    assert len(out.candidates) == 2


def test_unapproved_alias_is_provisional_and_never_resolved(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="kanda", language="mixed"), _catalog(), units_registry
    )
    assert out.status == "ambiguous_sku"
    assert out.selected is None
    assert out.candidates
    assert out.candidates[0].sku_id == "sku_onion"
    assert out.candidates[0].reason == "unapproved_alias_provisional"


def test_fuzzy_match_returns_candidates_not_resolution(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="pyaaz", language="hi_en"), _catalog(), units_registry
    )
    assert out.status in {"ambiguous_sku", "ambiguous_pack"}
    assert out.selected is None
    assert out.candidates
    assert out.candidates[0].sku_id == "sku_onion"


def test_unknown_item_not_found(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="chocolate syrup", language="en"),
        _catalog(),
        units_registry,
    )
    assert out.status == "not_found"
    assert out.candidates == []
    assert out.clarification_question is not None


def test_inactive_sku_is_not_returned(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="Old Onion", language="en"), _catalog(), units_registry
    )
    assert all(candidate.sku_id != "sku_inactive" for candidate in out.candidates)
    assert out.status != "resolved"


def test_dhaniya_bundle_resolves(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="dhaniya", language="hi_en"), _catalog(), units_registry
    )
    assert out.status == "resolved"
    assert out.selected is not None
    assert out.selected.pack_id == "pack_coriander_bundle"
    assert out.selected.base_unit == "each"


def test_invalid_quantity_rejected(units_registry) -> None:
    request = ResolveSkuAliasInput.model_construct(
        query_text="piyaj",
        language="hi_en",
        expected_category=None,
        requested_quantity=RequestedQuantity.model_construct(value=0, unit="kg"),
        pack_hint=None,
    )
    out = resolve_sku_alias(request, _catalog(), units_registry)
    assert out.status == "invalid_quantity"
    assert out.selected is None


def test_candidates_scores_are_bounded(units_registry) -> None:
    out = resolve_sku_alias(
        ResolveSkuAliasInput(query_text="onion", language="en"), _catalog(), units_registry
    )
    for candidate in out.candidates:
        assert 0.0 <= candidate.match_score <= 1.0
