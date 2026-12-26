#!/usr/bin/env python3
"""Check product-scope guardrails against forbidden integrations/frontends."""

from __future__ import annotations

import re
import sys

from parchi.config import PROJECT_ROOT

FORBIDDEN_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("WhatsApp wa.me link", re.compile(r"wa\.me/", re.IGNORECASE)),
    ("WhatsApp Graph API", re.compile(r"graph\.facebook\.com/.*/messages", re.IGNORECASE)),
    ("twilio SMS/WhatsApp SDK", re.compile(r"^\s*(import|from)\s+twilio\b", re.MULTILINE)),
    ("React/Next frontend file", re.compile(r"\.(tsx|jsx)$")),
]


def main() -> int:
    src = PROJECT_ROOT / "src" / "parchi"
    errors: list[str] = []
    for path in sorted(src.rglob("*")):
        if not path.is_file() or path.suffix not in {".py", ".tsx", ".jsx", ".js", ".ts"}:
            continue
        rel = str(path.relative_to(PROJECT_ROOT))
        for label, pattern in FORBIDDEN_PATTERNS:
            if pattern.search(rel):
                errors.append(f"{rel}: forbidden {label}")
        if path.suffix == ".py":
            text = path.read_text(encoding="utf-8")
            for label, pattern in FORBIDDEN_PATTERNS[:3]:
                if pattern.search(text):
                    errors.append(f"{rel}: forbidden {label}")
    if errors:
        for err in errors:
            sys.stderr.write(f"SCOPE FAIL: {err}\n")
        return 1
    sys.stdout.write("SCOPE OK: Telegram-only MVP boundaries intact\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
