"""Messy human intake: text/voice transcription -> LLM extraction -> deterministic resolution."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from parchi.config import Settings, get_settings
from parchi.db.models import Indent, Outlet
from parchi.errors import ValidationError
from parchi.providers.factory import ProviderBundle, record_provider_usage
from parchi.services import indents as indent_service
from parchi.services.audit import enqueue_outbox
from parchi.services.auth import Actor, require_permission
from parchi.services.callbacks import issue_callback_token
from parchi.tools.resolve_sku_alias import normalize_text

MAX_INTAKE_TEXT_LENGTH = 4000


@dataclass(frozen=True)
class IntakeOutcome:
    indent: Indent
    message_text: str
    clarification_count: int
    line_count: int


def _pack_buttons(
    session: Session,
    indent: Indent,
    lines: list[Any],
    *,
    allowed_role: str = "head_chef",
) -> list[list[dict[str, str]]]:
    rows: list[list[dict[str, str]]] = []
    for line in lines:
        if line.resolution_status == "resolved":
            continue
        candidates = line.candidates_json or []
        buttons: list[dict[str, str]] = []
        for index, candidate in enumerate(candidates[:4]):
            if not isinstance(candidate, dict):
                continue
            token = issue_callback_token(
                session,
                organization_id=indent.organization_id,
                entity_id=line.id,
                entity_version=indent.current_version,
                action=f"select_pack:{index}",
                allowed_role=allowed_role,
                allowed_user_ids=[],
                expires_in_seconds=3600,
            )
            label = f"{candidate.get('display_name', '')} {candidate.get('pack_label', '')}".strip()
            buttons.append(
                {
                    "text": label[:40] or "Select pack",
                    "callback_data": token.callback_data,
                }
            )
        if buttons:
            rows.append(buttons)
    return rows


def _summarize_message(
    session: Session,
    indent: Indent,
    lines: list[Any],
    *,
    prefix: str | None = None,
) -> tuple[str, list[list[dict[str, str]]]]:
    outlet = session.get(Outlet, indent.outlet_id)
    header = prefix or (
        "INDENT DRAFT" if indent.state != "NEEDS_CLARIFICATION" else "PACK CLARIFICATION NEEDED"
    )
    parts = [header, "", f"Outlet: {outlet.name if outlet else ''}", ""]
    for index, line in enumerate(lines, start=1):
        qty = ""
        if line.requested_quantity is not None and line.requested_unit:
            qty = f"  {line.requested_quantity} {line.requested_unit}"
        parts.append(f"{index}. {line.normalized_text}{qty}  [{line.resolution_status}]")
    parts.extend(["", f"Indent version: {indent.current_version}"])
    if indent.state == "NEEDS_CLARIFICATION":
        parts.append("")
        for line in lines:
            if line.resolution_status != "resolved" and line.clarification_question:
                parts.append(line.clarification_question)
    elif indent.state == "READY_FOR_PRICING":
        parts.append("")
        parts.append(
            "All lines resolved. Compare configured vendor rates for a deterministic "
            "landed-cost comparison."
        )
        parts.append("No vendor has been contacted and no order is approved.")
    rows = _pack_buttons(session, indent, lines)
    if indent.state == "READY_FOR_PRICING":
        token = issue_callback_token(
            session,
            organization_id=indent.organization_id,
            entity_id=indent.id,
            entity_version=indent.current_version,
            action="price_indent",
            allowed_role="head_chef",
            allowed_user_ids=[],
            expires_in_seconds=3600,
        )
        rows.append(
            [
                {
                    "text": "Compare Vendor Prices",
                    "callback_data": token.callback_data,
                }
            ]
        )
    return "\n".join(parts), rows


def _emit_draft_message(
    session: Session,
    indent: Indent,
    lines: list[Any],
    *,
    chat_id: int | None,
    thread_id: int | None,
    prefix: str | None = None,
) -> str:
    text, keyboard = _summarize_message(session, indent, lines, prefix=prefix)
    if chat_id is not None:
        digest = hashlib.sha256(
            json.dumps(
                [
                    indent.current_version,
                    indent.state,
                    len(lines),
                    json.dumps(keyboard, sort_keys=True),
                ],
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()[:10]
        enqueue_outbox(
            session,
            organization_id=indent.organization_id,
            idempotency_key=f"indent:{indent.id}:draft:v{indent.current_version}:{digest}",
            telegram_chat_id=chat_id,
            message_thread_id=thread_id,
            payload={
                "text": text,
                "reply_markup": {"inline_keyboard": keyboard} if keyboard else None,
            },
        )
    return text


def emit_indent_draft(
    session: Session,
    indent: Indent,
    lines: list[Any],
    *,
    chat_id: int | None,
    thread_id: int | None,
    prefix: str | None = None,
) -> str:
    return _emit_draft_message(
        session, indent, lines, chat_id=chat_id, thread_id=thread_id, prefix=prefix
    )


def intake_text(
    session: Session,
    *,
    actor: Actor,
    indent: Indent,
    text: str,
    providers: ProviderBundle,
    fixture_key: str | None = None,
    mode: str = "intake",
    chat_id: int | None = None,
    thread_id: int | None = None,
    settings: Settings | None = None,
    language: str = "mixed",
) -> IntakeOutcome:
    """Extract items via replaceable LLM adapter and resolve via deterministic tools."""
    require_permission(actor, "submit_indent")
    cleaned = text.strip()
    if not cleaned:
        raise ValidationError("Indent message is empty")
    if len(cleaned) > MAX_INTAKE_TEXT_LENGTH:
        raise ValidationError("Indent message exceeds the 4000 character limit")
    cfg = settings or get_settings()
    candidate_keys = []
    if fixture_key:
        candidate_keys.append(fixture_key)
    else:
        candidate_keys.append(f"message:{normalize_text(cleaned)}")
    parse_error: Exception | None = None
    parsed = None
    for key in candidate_keys:
        try:
            parsed = providers.llm.parse_intent(
                fixture_key=key,
                text=cleaned,
                language=language,
                revision=(mode == "revise"),
            )
            break
        except Exception as exc:  # provider errors are normalized upstream
            parse_error = exc
    if parsed is None:
        raise parse_error or ValidationError("Intent provider returned no result")
    if parsed.usage is not None:
        record_provider_usage(
            session,
            organization_id=actor.organization_id,
            outlet_id=indent.outlet_id,
            usage=parsed.usage,
            settings=cfg,
        )
    items = [
        indent_service.ParsedIntentItem(
            raw_text=item.raw_text or cleaned,
            query=item.query,
            quantity=Decimal(str(item.quantity)) if item.quantity is not None else None,
            unit=item.unit,
            pack_hint=item.pack_hint,
            category=item.category,
        )
        for item in parsed.items
    ]
    result = indent_service.apply_intent_items(
        session,
        indent=indent,
        actor=actor,
        items=items,
        reason="text_intake" if mode == "intake" else "natural_language_revision",
        mode=mode,
    )
    lines = result.lines
    prefix = None
    if mode == "revise":
        prefix = "REVISION SAVED"
    message = _emit_draft_message(
        session, indent, lines, chat_id=chat_id, thread_id=thread_id, prefix=prefix
    )
    unresolved = sum(1 for line in lines if line.resolution_status != "resolved")
    return IntakeOutcome(
        indent=indent,
        message_text=message,
        clarification_count=unresolved,
        line_count=len(lines),
    )


def intake_voice(
    session: Session,
    *,
    actor: Actor,
    indent: Indent,
    audio: bytes,
    filename: str,
    providers: ProviderBundle,
    fixture_key: str | None = None,
    text_fixture_key: str | None = None,
    mode: str = "intake",
    chat_id: int | None = None,
    thread_id: int | None = None,
    settings: Settings | None = None,
) -> IntakeOutcome:
    """Transcribe voice via STT adapter then run the exact same text path."""
    require_permission(actor, "submit_indent")
    cfg = settings or get_settings()
    transcript = providers.stt.transcribe(
        fixture_key=fixture_key or f"voice:{indent.id}",
        audio=audio,
        filename=filename,
    )
    record_provider_usage(
        session,
        organization_id=actor.organization_id,
        outlet_id=indent.outlet_id,
        usage=transcript.usage,
        settings=cfg,
    )
    return intake_text(
        session,
        actor=actor,
        indent=indent,
        text=transcript.text,
        providers=providers,
        fixture_key=text_fixture_key,
        mode=mode,
        chat_id=chat_id,
        thread_id=thread_id,
        settings=cfg,
    )


def start_or_get_indent(
    session: Session,
    *,
    actor: Actor,
    outlet: Outlet,
    business_date: Any,
    chat_id: int | None = None,
    thread_id: int | None = None,
) -> Indent:
    """Start a fresh indent or continue the current open draft for the day."""
    existing = indent_service.active_indent(
        session,
        organization_id=actor.organization_id,
        outlet_id=outlet.id,
        business_date=business_date,
    )
    if existing is not None and existing.state not in {"PRICED", "CONVERTED"}:
        return existing
    return indent_service.start_indent(
        session,
        actor=actor,
        outlet_id=outlet.id,
        business_date=business_date,
        chat_id=chat_id,
        thread_id=thread_id,
    )
