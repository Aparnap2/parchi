"""Closing-indent intake, SKU resolution, pack clarification and revisions."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from parchi.config import get_units_registry
from parchi.db.models import Indent, IndentLine, IndentRevision, Outlet, Sku, SkuPack
from parchi.domain.units import to_base_quantity
from parchi.errors import AuthorizationError, ConflictError, NotFoundError, ValidationError
from parchi.services.audit import append_audit, enqueue_outbox
from parchi.services.auth import Actor, require_permission
from parchi.services.catalog import load_sku_catalog
from parchi.tools.resolve_sku_alias import normalize_text, resolve_sku_alias
from parchi.tools.schemas import RequestedQuantity, ResolveSkuAliasInput


@dataclass(frozen=True)
class ParsedIntentItem:
    raw_text: str
    query: str
    quantity: Decimal | None = None
    unit: str | None = None
    pack_hint: str | None = None
    category: str | None = None


@dataclass
class IndentApplyResult:
    indent: Indent
    lines: list[IndentLine] = field(default_factory=list)
    created_count: int = 0


def _line_snapshot(line: IndentLine) -> dict[str, Any]:
    return {
        "id": str(line.id),
        "sequence": line.line_sequence,
        "raw_text": line.raw_text,
        "normalized_text": line.normalized_text,
        "sku_id": str(line.sku_id) if line.sku_id else None,
        "pack_id": str(line.pack_id) if line.pack_id else None,
        "requested_quantity": str(line.requested_quantity)
        if line.requested_quantity is not None
        else None,
        "requested_unit": line.requested_unit,
        "resolved_base_quantity": (
            str(line.resolved_base_quantity) if line.resolved_base_quantity is not None else None
        ),
        "resolution_status": line.resolution_status,
        "clarification_question": line.clarification_question,
        "candidates": line.candidates_json,
    }


def indent_snapshot(indent: Indent, lines: list[IndentLine]) -> dict[str, Any]:
    return {
        "indent_id": str(indent.id),
        "outlet_id": str(indent.outlet_id),
        "business_date": indent.business_date.isoformat(),
        "state": indent.state,
        "version": indent.current_version,
        "lines": [_line_snapshot(line) for line in lines],
    }


def _write_revision(
    session: Session, indent: Indent, lines: list[IndentLine], actor: Actor, reason: str
) -> IndentRevision:
    snapshot = indent_snapshot(indent, lines)
    existing = session.execute(
        select(IndentRevision).where(
            IndentRevision.indent_id == indent.id,
            IndentRevision.version == indent.current_version,
        )
    ).scalar_one_or_none()
    if existing is not None:
        # Version 1 is the consolidated multi-message draft. In-place updates
        # are allowed only before any revision/version increment; every later
        # version stays immutable.
        if indent.current_version == 1 and existing.change_reason in {"initial", "intake"}:
            existing.revision_json = snapshot
            existing.change_reason = reason
            existing.changed_by = actor.user_id
            session.flush()
            return existing
        raise ConflictError("Revision version already exists")
    revision = IndentRevision(
        organization_id=indent.organization_id,
        indent_id=indent.id,
        version=indent.current_version,
        revision_json=snapshot,
        changed_by=actor.user_id,
        change_reason=reason,
    )
    session.add(revision)
    session.flush()
    return revision


def _recompute_state(indent: Indent, lines: list[IndentLine]) -> str:
    if not lines:
        return "COLLECTING"
    unresolved = [line for line in lines if line.resolution_status != "resolved"]
    return "NEEDS_CLARIFICATION" if unresolved else "READY_FOR_PRICING"


def _resolve_line(
    session: Session, indent: Indent, line: IndentLine, *, pack_hint: str | None = None
) -> None:
    catalog = load_sku_catalog(session, indent.organization_id)
    requested_quantity: RequestedQuantity | None = None
    if line.requested_quantity is not None and line.requested_unit:
        requested_quantity = RequestedQuantity(
            value=float(line.requested_quantity),
            unit=line.requested_unit,  # type: ignore[arg-type]
        )
    request = ResolveSkuAliasInput(
        query_text=line.normalized_text or line.raw_text,
        language="mixed",
        expected_category=None,
        requested_quantity=requested_quantity,
        pack_hint=pack_hint,
    )
    result = resolve_sku_alias(request, catalog)
    line.candidates_json = [candidate.model_dump(mode="json") for candidate in result.candidates]
    line.clarification_question = result.clarification_question
    line.resolution_status = result.status

    if result.selected is not None:
        line.sku_id = uuid.UUID(result.selected.sku_id)
        line.pack_id = uuid.UUID(result.selected.pack_id)
        line.resolution_status = "resolved"
        line.clarification_question = None
        if line.requested_quantity is not None and line.requested_unit:
            pack = session.get(SkuPack, line.pack_id)
            if pack is not None:
                if line.requested_unit == "pack":
                    base_qty = Decimal(line.requested_quantity) * Decimal(pack.base_quantity)
                else:
                    base = to_base_quantity(
                        Decimal(line.requested_quantity),
                        line.requested_unit,
                        get_units_registry(),
                    )
                    if base.base_unit != pack.base_unit:
                        line.resolution_status = "unit_mismatch"
                        line.clarification_question = (
                            f"{line.normalized_text} is tracked in {pack.base_unit}, "
                            f"not {base.base_unit}. Please confirm the quantity unit."
                        )
                        line.pack_id = None
                        return
                    base_qty = base.quantity
                line.resolved_base_quantity = base_qty
    else:
        # Preserve a best-effort SKU link only when all candidates agree.
        sku_ids = {candidate.sku_id for candidate in result.candidates}
        if len(sku_ids) == 1:
            line.sku_id = uuid.UUID(next(iter(sku_ids)))
        else:
            line.sku_id = None
        line.pack_id = None
        line.resolved_base_quantity = None


def start_indent(
    session: Session,
    *,
    actor: Actor,
    outlet_id: uuid.UUID,
    business_date: date,
    chat_id: int | None = None,
    thread_id: int | None = None,
) -> Indent:
    require_permission(actor, "submit_indent")
    outlet = session.get(Outlet, outlet_id)
    if outlet is None or outlet.organization_id != actor.organization_id:
        raise AuthorizationError("Outlet is not available to this organization")
    indent = Indent(
        organization_id=actor.organization_id,
        outlet_id=outlet_id,
        business_date=business_date,
        state="COLLECTING",
        current_version=1,
        created_by=actor.user_id,
    )
    session.add(indent)
    session.flush()
    _write_revision(session, indent, [], actor, "initial")
    append_audit(
        session,
        organization_id=actor.organization_id,
        outlet_id=outlet_id,
        actor_user_id=actor.user_id,
        entity_type="indent",
        entity_id=indent.id,
        entity_version=1,
        action="indent_started",
        after={"business_date": business_date.isoformat()},
    )
    if chat_id is not None:
        enqueue_outbox(
            session,
            organization_id=actor.organization_id,
            idempotency_key=f"indent:{indent.id}:started:v1",
            telegram_chat_id=chat_id,
            message_thread_id=thread_id,
            payload={
                "text": (
                    "CLOSING INDENT STARTED\n\n"
                    f"Outlet: {outlet.name}\n"
                    f"Business date: {business_date.isoformat()}\n\n"
                    "Send your requirements using text, voice note or photo of a "
                    "handwritten indent. You can send multiple messages. I will "
                    "create one consolidated draft."
                )
            },
        )
    return indent


def list_indent_lines(session: Session, indent_id: uuid.UUID) -> list[IndentLine]:
    return list(
        session.execute(
            select(IndentLine)
            .where(IndentLine.indent_id == indent_id)
            .order_by(IndentLine.line_sequence)
        )
        .scalars()
        .all()
    )


def get_indent(session: Session, indent_id: uuid.UUID) -> tuple[Indent, list[IndentLine]]:
    indent = session.get(Indent, indent_id)
    if indent is None:
        raise NotFoundError("Indent not found")
    return indent, list_indent_lines(session, indent.id)


def active_indent(
    session: Session, *, organization_id: uuid.UUID, outlet_id: uuid.UUID, business_date: date
) -> Indent | None:
    """Return the latest open indent for an outlet's business date."""
    return (
        session.execute(
            select(Indent)
            .where(
                Indent.organization_id == organization_id,
                Indent.outlet_id == outlet_id,
                Indent.business_date == business_date,
            )
            .order_by(Indent.current_version.desc(), Indent.updated_at.desc())
        )
        .scalars()
        .first()
    )


def apply_intent_items(
    session: Session,
    *,
    indent: Indent,
    actor: Actor,
    items: list[ParsedIntentItem],
    reason: str = "intake",
    mode: str = "intake",
    allow_priced_revision: bool = False,
) -> IndentApplyResult:
    """Attach parsed items to an indent (new lines or natural-language revisions).

    Multiple intake messages before the first revision stay in version 1 as a
    consolidated draft. ``mode="revise"`` (or any edit after a revision exists)
    increments the version, updates only referenced lines and keeps old
    revisions immutable (FR-28..30). A post-approval edit supplies
    ``allow_priced_revision=True`` so the caller can invalidate the PO approval.
    """
    require_permission(actor, "submit_indent")
    if indent.state in {"PRICED", "CONVERTED"} and not allow_priced_revision:
        raise ConflictError("Indent is already priced; start a new indent")
    lines = list_indent_lines(session, indent.id)
    is_revision = bool(lines) and (mode == "revise" or indent.current_version > 1)
    if is_revision:
        indent.current_version += 1
        indent.state = "COLLECTING"
        session.flush()

    created: list[IndentLine] = []
    next_sequence = max((line.line_sequence for line in lines), default=0) + 1
    for item in items:
        query_norm = normalize_text(item.query)
        existing: IndentLine | None = None
        if is_revision:
            for line in lines:
                if line.normalized_text == query_norm:
                    existing = line
                    break
        if existing is not None:
            existing.raw_text = item.raw_text
            existing.requested_quantity = item.quantity
            existing.requested_unit = item.unit
            _resolve_line(session, indent, existing, pack_hint=item.pack_hint)
            continue
        line = IndentLine(
            organization_id=indent.organization_id,
            indent_id=indent.id,
            line_sequence=next_sequence,
            raw_text=item.raw_text,
            normalized_text=query_norm,
            requested_quantity=item.quantity,
            requested_unit=item.unit,
            resolution_status="pending",
            candidates_json=[],
        )
        next_sequence += 1
        session.add(line)
        lines.append(line)
        session.flush()
        _resolve_line(session, indent, line, pack_hint=item.pack_hint)
        created.append(line)

    indent.state = _recompute_state(indent, lines)
    session.flush()
    _write_revision(session, indent, lines, actor, reason)
    append_audit(
        session,
        organization_id=indent.organization_id,
        outlet_id=indent.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="indent",
        entity_id=indent.id,
        entity_version=indent.current_version,
        action="indent_revised" if is_revision else "indent_lines_added",
        after={"state": indent.state, "line_count": len(lines), "reason": reason},
    )
    return IndentApplyResult(indent=indent, lines=lines, created_count=len(created))


def select_indent_pack(
    session: Session,
    *,
    indent: Indent,
    actor: Actor,
    line_id: uuid.UUID,
    pack_id: uuid.UUID,
) -> tuple[IndentLine, list[IndentLine]]:
    """Human pack selection resolves a previously ambiguous line (EC-15)."""
    require_permission(actor, "resolve_clarification")
    lines = list_indent_lines(session, indent.id)
    target = next((line for line in lines if line.id == line_id), None)
    if target is None or target.sku_id is None:
        raise NotFoundError("Indent line not found")
    pack = session.get(SkuPack, pack_id)
    if pack is None or pack.sku_id != target.sku_id:
        raise ValidationError("Selected pack does not belong to the requested SKU")
    target.pack_id = pack.id
    if target.requested_quantity is not None and target.requested_unit:
        if target.requested_unit == "pack":
            base_qty = Decimal(target.requested_quantity) * Decimal(pack.base_quantity)
        else:
            base = to_base_quantity(
                Decimal(target.requested_quantity),
                target.requested_unit,
                get_units_registry(),
            )
            if base.base_unit != pack.base_unit:
                raise ValidationError("Requested unit is incompatible with selected pack")
            base_qty = base.quantity
        target.resolved_base_quantity = base_qty
    target.resolution_status = "resolved"
    target.clarification_question = None
    indent.current_version += 1
    indent.state = _recompute_state(indent, lines)
    session.flush()
    _write_revision(session, indent, lines, actor, f"pack_selected:{pack.pack_label}")
    sku = session.get(Sku, target.sku_id)
    append_audit(
        session,
        organization_id=indent.organization_id,
        outlet_id=indent.outlet_id,
        actor_user_id=actor.user_id,
        entity_type="indent",
        entity_id=indent.id,
        entity_version=indent.current_version,
        action="pack_selected",
        before={"line_id": str(target.id), "status": "ambiguous_pack"},
        after={
            "line_id": str(target.id),
            "sku_code": sku.sku_code if sku else None,
            "pack_label": pack.pack_label,
        },
    )
    return target, lines


def indent_summary_text(indent: Indent, lines: list[IndentLine]) -> str:
    resolved = sum(1 for line in lines if line.resolution_status == "resolved")
    clarifications = len(lines) - resolved
    output = ["INDENT DRAFT", f"Business date: {indent.business_date.isoformat()}", ""]
    for index, line in enumerate(lines, start=1):
        status = line.resolution_status
        qty = ""
        if line.requested_quantity is not None and line.requested_unit:
            qty = f"{Decimal(line.requested_quantity).normalize()} {line.requested_unit}"
        output.append(f"{index}. {line.normalized_text.title()} {qty} [{status}]")
    output.extend(["", f"Resolved: {resolved}", f"Needs clarification: {clarifications}"])
    for line in lines:
        if line.resolution_status != "resolved" and line.clarification_question:
            output.extend(["", line.clarification_question])
    return "\n".join(output)
