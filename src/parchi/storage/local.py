"""Document storage abstraction (local filesystem by default)."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from parchi.config import Settings, get_settings, resolve_path


class DocumentStorage(Protocol):
    def save(self, *, key: str, content: bytes) -> str: ...
    def read(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


class LocalDocumentStorage:
    """Store uploaded evidence under a configured root with path containment."""

    def __init__(self, root: Path | None = None) -> None:
        settings = get_settings()
        self.root = (root or resolve_path(settings.storage_root)).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        candidate = (self.root / key).resolve()
        if self.root not in candidate.parents and candidate != self.root:
            raise ValueError("Storage key escapes the configured root")
        return candidate

    def save(self, *, key: str, content: bytes) -> str:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return key

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()


def default_storage(settings: Settings | None = None) -> LocalDocumentStorage:
    cfg = settings or get_settings()
    return LocalDocumentStorage(resolve_path(cfg.storage_root))
