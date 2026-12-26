"""Telegram Bot API media download helper (live mode only)."""

from __future__ import annotations

import httpx

from parchi.errors import ProviderUnavailableError


class TelegramMediaLoader:
    def __init__(
        self,
        bot_token: str,
        *,
        base_url: str = "https://api.telegram.org",
        timeout_seconds: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not bot_token:
            raise ProviderUnavailableError("TELEGRAM_BOT_TOKEN is required for media download")
        self._client = httpx.Client(
            base_url=f"{base_url.rstrip('/')}/bot{bot_token}",
            timeout=timeout_seconds,
            transport=transport,
        )

    def download(self, file_id: str) -> bytes:
        response = self._client.get("/getFile", params={"file_id": file_id})
        if response.status_code != 200:
            raise ProviderUnavailableError("Telegram getFile failed")
        payload = response.json()
        file_path = (payload.get("result") or {}).get("file_path")
        if not file_path:
            raise ProviderUnavailableError("Telegram getFile returned no file_path")
        download = self._client.get(f"/file/{file_path}")
        if download.status_code != 200:
            raise ProviderUnavailableError("Telegram file download failed")
        return download.content
