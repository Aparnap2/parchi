"""Tool 1: deterministic SKU alias and pack resolution (PRD §5.3)."""

from __future__ import annotations

import difflib
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from parchi.config import UnitsRegistry, get_units_registry
from parchi.domain.records import AliasRecord, PackRecord, SkuRecord
from parchi.tools.schemas import (
    ResolveSkuAliasInput,
    ResolveSkuAliasOutput,
    SelectedSkuPack,
    SkuCandidate,
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_NUM_UNIT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+)")


def normalize_text(text: str) -> str:
    """Lowercase, strip punctuation and collapse whitespace."""
    tokens = _TOKEN_RE.findall(text.lower())
    return " ".join(tokens)


def compact_text(text: str) -> str:
    return normalize_text(text).replace(" ", "")


@dataclass(frozen=True)
class SkuCatalog:
    skus: tuple[SkuRecord, ...]
    packs: tuple[PackRecord, ...]
    aliases: tuple[AliasRecord, ...]


@dataclass(frozen=True)
class _ScoredSku:
    sku: SkuRecord
    score: float
    reason: str


def _token_set(text: str) -> set[str]:
    return set(normalize_text(text).split())


def _text_score(query: str, candidate: str) -> float:
    q_norm = normalize_text(query)
    c_norm = normalize_text(candidate)
    if not q_norm or not c_norm:
        return 0.0
    ratio = difflib.SequenceMatcher(None, q_norm, c_norm).ratio()
    q_tokens = set(q_norm.split())
    c_tokens = set(c_norm.split())
    if q_tokens and c_tokens:
        overlap = len(q_tokens & c_tokens) / len(q_tokens | c_tokens)
        if q_tokens <= c_tokens or c_tokens <= q_tokens:
            overlap = max(
                overlap, 0.9 * min(len(q_tokens), len(c_tokens)) / max(len(q_tokens), len(c_tokens))
            )
    else:
        overlap = 0.0
    compact_q = q_norm.replace(" ", "")
    compact_c = c_norm.replace(" ", "")
    contained = 0.85 if (compact_q and (compact_q in compact_c or compact_c in compact_q)) else 0.0
    return max(ratio, overlap, contained)


def _pack_hint_matches(hint: str, pack: PackRecord) -> bool:
    h = normalize_text(hint)
    if not h:
        return False
    label = normalize_text(pack.pack_label)
    purchase_unit = normalize_text(pack.purchase_unit)
    if h in {label, purchase_unit, compact_text(label), compact_text(purchase_unit)}:
        return True
    if h and (h in label or h in purchase_unit):
        return True
    compact_h = compact_text(hint)
    if compact_h and (compact_h in compact_text(label) or compact_h in compact_text(purchase_unit)):
        return True
    # Match "5 l" / "5l" / "5 litre" against explicit pack base quantity.
    m = _NUM_UNIT_RE.search(h)
    if m:
        try:
            qty = Decimal(m.group(1))
        except InvalidOperation:
            return False
        unit = m.group(2)
        base_qty = pack.base_quantity.normalize()
        unit_aliases = {
            "g": {"g", "gm", "gms", "gram", "grams"},
            "kg": {"kg", "kgs", "kilo", "kilos", "kilogram", "kilograms"},
            "ml": {"ml", "mls", "millilitre", "milliliter"},
            "l": {"l", "litre", "liter", "liters", "litres", "ltr"},
            "each": {"each", "pc", "pcs", "piece", "pieces", "no", "nos"},
        }
        expected_unit = "each" if unit in {"pc", "pcs", "piece", "pieces", "no", "nos"} else unit
        if expected_unit in {"l", "litre", "liter", "litres", "liters"}:
            expected_unit = "l"
        if expected_unit not in {"bundle", "dozen"}:
            matches_unit = unit in unit_aliases.get(expected_unit, {expected_unit})
            if matches_unit and qty == base_qty:
                return True
    return False


def _pack_label_listing(packs: list[PackRecord]) -> str:
    labels = [pack.pack_label for pack in packs]
    if len(labels) == 1:
        return labels[0]
    return ", ".join(labels[:-1]) + f" or {labels[-1]}"


def _candidate_for(sku: SkuRecord, pack: PackRecord, score: float, reason: str) -> SkuCandidate:
    return SkuCandidate(
        sku_id=sku.id,
        pack_id=pack.id,
        display_name=sku.canonical_name,
        pack_label=pack.pack_label,
        match_score=round(max(0.0, min(1.0, score)), 4),
        reason=reason,
    )


def resolve_sku_alias(
    request: ResolveSkuAliasInput,
    catalog: SkuCatalog,
    units_registry: UnitsRegistry | None = None,
) -> ResolveSkuAliasOutput:
    """Resolve informal kitchen text to a canonical SKU and purchase pack.

    Exact approved aliases (or canonical SKU names/codes) are required to
    reach ``resolved``. Fuzzy matches and unapproved aliases only ever produce
    candidates and a clarification question.
    """
    registry = units_registry or get_units_registry()

    # Quantity validation is independent from SKU resolution.
    if request.requested_quantity is not None:
        unit = request.requested_quantity.unit
        if request.requested_quantity.value <= 0 or not registry.is_known(unit):
            return ResolveSkuAliasOutput(
                status="invalid_quantity",
                selected=None,
                candidates=[],
                clarification_question=(
                    "Please send a positive quantity with a supported unit "
                    "(g, kg, ml, litre, each, bundle, dozen, pack)."
                ),
            )

    active_skus = {sku.id: sku for sku in catalog.skus if sku.is_active}
    packs_by_sku: dict[str, list[PackRecord]] = defaultdict(list)
    for pack in catalog.packs:
        if pack.is_active and pack.sku_id in active_skus:
            packs_by_sku[pack.sku_id].append(pack)
    for pack_list in packs_by_sku.values():
        pack_list.sort(key=lambda p: (p.base_quantity, p.pack_label, p.id))

    query_norm = normalize_text(request.query_text)
    query_compact = compact_text(request.query_text)

    exact_sku_ids: set[str] = set()
    approved_aliases_by_sku: dict[str, list[AliasRecord]] = defaultdict(list)
    provisional_aliases: list[AliasRecord] = []
    for alias in catalog.aliases:
        if alias.sku_id not in active_skus:
            continue
        if alias.approved:
            approved_aliases_by_sku[alias.sku_id].append(alias)
            if (
                normalize_text(alias.alias_text) == query_norm
                or compact_text(alias.alias_text) == query_compact
            ):
                exact_sku_ids.add(alias.sku_id)
        else:
            provisional_aliases.append(alias)

    for sku in active_skus.values():
        if (
            normalize_text(sku.canonical_name) == query_norm
            or compact_text(sku.canonical_name) == query_compact
            or sku.sku_code.lower() == query_norm.replace(" ", "")
        ):
            exact_sku_ids.add(sku.id)

    if exact_sku_ids:
        matched = [active_skus[sku_id] for sku_id in sorted(exact_sku_ids)]
        if len(matched) == 1:
            sku = matched[0]
            packs = packs_by_sku.get(sku.id, [])
            if not packs:
                return ResolveSkuAliasOutput(
                    status="not_found",
                    selected=None,
                    candidates=[],
                    clarification_question=(
                        f"{sku.canonical_name} has no active purchasing pack configured."
                    ),
                )
            if request.pack_hint:
                hint_matches = [p for p in packs if _pack_hint_matches(request.pack_hint, p)]
                if len(hint_matches) == 1:
                    chosen = hint_matches[0]
                    return ResolveSkuAliasOutput(
                        status="resolved",
                        selected=SelectedSkuPack(
                            sku_id=sku.id,
                            pack_id=chosen.id,
                            display_name=sku.canonical_name,
                            base_unit=chosen.base_unit,
                        ),
                        candidates=[_candidate_for(sku, chosen, 1.0, "exact_alias_and_pack_hint")],
                        clarification_question=None,
                    )
                if len(hint_matches) > 1:
                    return ResolveSkuAliasOutput(
                        status="ambiguous_pack",
                        selected=None,
                        candidates=[
                            _candidate_for(sku, p, 0.99, "pack_hint_matches_multiple_packs")
                            for p in hint_matches
                        ],
                        clarification_question=(
                            f"Pack hint {request.pack_hint!r} matches multiple packs for "
                            f"{sku.canonical_name}: {_pack_label_listing(hint_matches)}. "
                            "Which one do you want?"
                        ),
                    )
            if len(packs) == 1:
                chosen = packs[0]
                return ResolveSkuAliasOutput(
                    status="resolved",
                    selected=SelectedSkuPack(
                        sku_id=sku.id,
                        pack_id=chosen.id,
                        display_name=sku.canonical_name,
                        base_unit=chosen.base_unit,
                    ),
                    candidates=[_candidate_for(sku, chosen, 1.0, "exact_alias_single_pack")],
                    clarification_question=None,
                )
            reason = "SKU matched, pack not resolved"
            if request.pack_hint:
                reason = f"pack hint {request.pack_hint!r} did not match a configured pack"
            return ResolveSkuAliasOutput(
                status="ambiguous_pack",
                selected=None,
                candidates=[_candidate_for(sku, p, 0.99, reason) for p in packs],
                clarification_question=(
                    f"Did you mean the {_pack_label_listing(packs)} for {sku.canonical_name}?"
                ),
            )
        # Multiple SKUs matched an exact alias/name -> ambiguous_sku.
        candidates: list[SkuCandidate] = []
        for sku in matched[:5]:
            packs = packs_by_sku.get(sku.id, [])
            for pack in packs[:3]:
                candidates.append(_candidate_for(sku, pack, 0.95, "exact_match_multiple_skus"))
        return ResolveSkuAliasOutput(
            status="ambiguous_sku",
            selected=None,
            candidates=candidates,
            clarification_question=(
                "More than one SKU matched this description. Which item did you mean?"
            ),
        )

    # Fuzzy matching returns candidates only, never an authorization to buy.
    scored: list[_ScoredSku] = []
    for sku in active_skus.values():
        best = _text_score(request.query_text, sku.canonical_name)
        reason = "fuzzy_canonical_name"
        best_alias = best
        best_alias_reason = reason
        for alias in approved_aliases_by_sku.get(sku.id, []):
            score = _text_score(request.query_text, alias.alias_text)
            if score > best_alias:
                best_alias = score
                best_alias_reason = "fuzzy_approved_alias"
        for alias in provisional_aliases:
            if alias.sku_id != sku.id:
                continue
            score = min(0.8, _text_score(request.query_text, alias.alias_text))
            if score > best_alias:
                best_alias = score
                best_alias_reason = "unapproved_alias_provisional"
        best = best_alias
        reason = best_alias_reason
        if (
            request.expected_category
            and sku.category
            and normalize_text(sku.category) == normalize_text(request.expected_category)
        ):
            best = min(1.0, best + 0.03)
            reason = f"{reason}+category_match"
        if best >= 0.55:
            scored.append(_ScoredSku(sku=sku, score=best, reason=reason))

    scored.sort(key=lambda item: (-item.score, item.sku.canonical_name))
    if not scored:
        return ResolveSkuAliasOutput(
            status="not_found",
            selected=None,
            candidates=[],
            clarification_question=(
                f"I couldn't match {request.query_text!r} to a configured SKU. "
                "Please confirm the item name."
            ),
        )

    candidates = []
    for item in scored[:5]:
        packs = packs_by_sku.get(item.sku.id, [])
        if not packs:
            continue
        for pack in packs[:2]:
            candidates.append(_candidate_for(item.sku, pack, item.score, item.reason))
    candidates = candidates[:5]
    if not candidates:
        return ResolveSkuAliasOutput(
            status="not_found",
            selected=None,
            candidates=[],
            clarification_question=(
                f"The closest SKU for {request.query_text!r} has no active purchasing pack."
            ),
        )
    top_sku_ids = {c.sku_id for c in candidates}
    if len(top_sku_ids) == 1:
        top = scored[0]
        packs = packs_by_sku[top.sku.id]
        return ResolveSkuAliasOutput(
            status="ambiguous_pack" if len(packs) > 1 else "ambiguous_sku",
            selected=None,
            candidates=candidates,
            clarification_question=(
                f"Did you mean {packs[0].pack_label} of {top.sku.canonical_name}?"
                if len(packs) == 1
                else f"Did you mean the {_pack_label_listing(packs)} for {top.sku.canonical_name}?"
            ),
        )
    top_names = ", ".join(item.sku.canonical_name for item in scored[:3])
    return ResolveSkuAliasOutput(
        status="ambiguous_sku",
        selected=None,
        candidates=candidates,
        clarification_question=f"Which item did you mean: {top_names}?",
    )
