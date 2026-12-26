"""Normalized Telegram update envelope (framework-independent core)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal


def _as_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True)
class TelegramEvent:
    update_id: int
    kind: Literal["message", "callback", "ignored"]
    chat_id: int
    telegram_user_id: int
    username: str | None = None
    text: str | None = None
    is_topic_message: bool = False
    message_thread_id: int | None = None
    callback_data: str | None = None
    callback_query_id: str | None = None
    file_id: str | None = None
    media_kind: Literal["voice", "photo", "document", "none"] = "none"
    file_name: str | None = None
    content_type: str | None = None
    caption: str | None = None


def parse_telegram_update(raw: dict[str, Any]) -> TelegramEvent | None:
    """Parse only supported Telegram update kinds; unsupported updates are ignored."""
    update_id = raw.get("update_id")
    if not isinstance(update_id, int):
        return None
    if isinstance(raw.get("callback_query"), dict):
        callback = _as_dict(raw.get("callback_query"))
        sender = _as_dict(callback.get("from"))
        callback_message = _as_dict(callback.get("message"))
        chat = _as_dict(callback_message.get("chat"))
        if "id" not in sender or "id" not in chat:
            return None
        user_id = int(sender["id"])
        chat_id = int(chat["id"])
        return TelegramEvent(
            update_id=update_id,
            kind="callback",
            chat_id=chat_id,
            telegram_user_id=user_id,
            username=sender.get("username"),
            callback_data=str(callback.get("data", "")),
            callback_query_id=str(callback.get("id", "")),
            is_topic_message=bool(callback_message.get("is_topic_message", False)),
            message_thread_id=callback_message.get("message_thread_id"),
        )
    raw_message = raw.get("message")
    if not isinstance(raw_message, dict):
        return None
    message: dict[str, Any] = raw_message
    sender = _as_dict(message.get("from"))
    chat = _as_dict(message.get("chat"))
    if "id" not in sender or "id" not in chat:
        return None
    media_kind: Literal["voice", "photo", "document", "none"] = "none"
    file_id: str | None = None
    file_name: str | None = None
    content_type: str | None = None
    voice = _as_dict(message.get("voice"))
    document = _as_dict(message.get("document"))
    photos = message.get("photo")
    if voice:
        media_kind = "voice"
        file_id = str(voice.get("file_id", ""))
        file_name = "voice.ogg"
        content_type = str(voice.get("mime_type", "audio/ogg"))
    elif document:
        media_kind = "document"
        file_id = str(document.get("file_id", ""))
        file_name = str(document.get("file_name", "document.bin"))
        content_type = str(document.get("mime_type", "application/octet-stream"))
    elif isinstance(photos, list) and photos:
        # Telegram sends ascending sizes; use the largest compressed photo.
        largest = _as_dict(photos[-1])
        if largest:
            media_kind = "photo"
            file_id = str(largest.get("file_id", ""))
            file_name = "photo.jpg"
            content_type = "image/jpeg"
    return TelegramEvent(
        update_id=update_id,
        kind="message",
        chat_id=int(chat["id"]),
        telegram_user_id=int(sender["id"]),
        username=sender.get("username"),
        text=str(message.get("text", "")).strip() or None,
        caption=str(message.get("caption", "")).strip() or None,
        is_topic_message=bool(message.get("is_topic_message", False)),
        message_thread_id=message.get("message_thread_id"),
        file_id=file_id or None,
        media_kind=media_kind,
        file_name=file_name,
        content_type=content_type,
    )
