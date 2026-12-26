"""Minimal aiogram 3 bot wiring delegating to the idempotent orchestrator.

No polling or network calls happen on import. Use ``build_dispatcher`` for
testing or ``TelegramBotApp.run_polling`` for local development.
"""

from __future__ import annotations

from typing import Any

from aiogram import Bot, Dispatcher, Router
from aiogram.types import CallbackQuery, Message, Update

from parchi.bot.media import TelegramMediaLoader
from parchi.bot.orchestrator import MediaLoader, ProcessResult, process_update
from parchi.config import Settings, get_settings
from parchi.db.base import create_db_engine
from parchi.errors import ProviderUnavailableError
from parchi.providers.factory import ProviderBundle, build_providers
from parchi.services.outbox import MessageSender, default_sender
from parchi.storage.local import DocumentStorage, default_storage


def build_dispatcher(
    *,
    engine: Any,
    settings: Settings | None = None,
    providers: ProviderBundle | None = None,
    sender: MessageSender | None = None,
    storage: DocumentStorage | None = None,
    media_loader: MediaLoader | None = None,
) -> Dispatcher:
    """Create an aiogram 3 ``Dispatcher`` wired to ``process_update``."""
    cfg = settings or get_settings()
    active_providers = providers or build_providers(cfg)
    active_sender = sender or default_sender(cfg)
    active_storage = storage or default_storage(cfg)
    dispatcher = Dispatcher()
    router = Router(name="parchi")

    def _dispatch(raw_update: dict[str, Any]) -> ProcessResult:
        return process_update(
            engine,
            raw_update,
            providers=active_providers,
            sender=active_sender,
            storage=active_storage,
            settings=cfg,
            media_loader=media_loader,
        )

    @router.message()
    async def on_message(message: Message, event_update: Update) -> None:
        raw = event_update.model_dump(mode="json", exclude_none=True)
        _dispatch(raw)

    @router.callback_query()
    async def on_callback(query: CallbackQuery, event_update: Update) -> None:
        raw = event_update.model_dump(mode="json", exclude_none=True)
        _dispatch(raw)
        if query.id:
            await query.answer()

    dispatcher.include_router(router)
    return dispatcher


class TelegramBotApp:
    """Self-contained aiogram 3 runtime wrapper for local polling."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if not self.settings.telegram_bot_token:
            raise ProviderUnavailableError("TELEGRAM_BOT_TOKEN is required to run TelegramBotApp")
        self.bot = Bot(token=self.settings.telegram_bot_token)
        self.engine = create_db_engine(self.settings.database_url)
        loader = TelegramMediaLoader(
            self.settings.telegram_bot_token,
            base_url=self.settings.telegram_api_base_url,
        )
        self.media_loader: MediaLoader = lambda event: (
            loader.download(event.file_id) if event.file_id else b""
        )
        self.dispatcher = build_dispatcher(
            engine=self.engine,
            settings=self.settings,
            media_loader=self.media_loader,
        )

    async def run_polling(self) -> None:
        """Start long-polling against the Telegram Bot API."""
        await self.dispatcher.start_polling(self.bot)
