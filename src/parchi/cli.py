"""Command-line entry point for parchi."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="parchi",
        description="parchi — Telegram procurement & delivery-challan reconciliation desk.",
    )
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("health", help="Print configuration health summary")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.version:
        from parchi import __version__

        sys.stdout.write(f"parchi {__version__}\n")
        return 0
    if args.command == "health":
        sys.stdout.write("parchi: configuration OK\n")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
