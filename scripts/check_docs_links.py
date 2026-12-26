#!/usr/bin/env python3
"""Validate relative markdown links across README.md and docs/."""

from __future__ import annotations

import re
import sys

from parchi.config import PROJECT_ROOT

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]+)?\)")


def main() -> int:
    files = [PROJECT_ROOT / "README.md", *sorted((PROJECT_ROOT / "docs").rglob("*.md"))]
    errors: list[str] = []
    checked = 0
    for md in files:
        if not md.exists():
            continue
        text = md.read_text(encoding="utf-8")
        for target in LINK_RE.findall(text):
            target = target.strip()
            if not target or target.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (md.parent / target).resolve()
            checked += 1
            if not resolved.exists():
                rel_md = md.relative_to(PROJECT_ROOT)
                errors.append(f"{rel_md}: broken link -> {target}")
    if errors:
        for err in errors:
            sys.stderr.write(f"LINK FAIL: {err}\n")
        return 1
    sys.stdout.write(
        f"LINKS OK: {checked} relative links verified across {len(files)} markdown files\n"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
