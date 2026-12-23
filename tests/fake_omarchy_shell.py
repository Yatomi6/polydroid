#!/usr/bin/env python3
"""Faux omarchy-shell pour les tests : gère uniquement le DND."""

from __future__ import annotations

import os
import sys
from pathlib import Path

STATE_FILE = Path(os.environ.get("FAKE_OMARCHY_STATE") or "/tmp/polydroid-fake-omarchy-dnd")


def read_state() -> str:
    try:
        return STATE_FILE.read_text(encoding="utf-8").strip() or "off"
    except OSError:
        return "off"


def write_state(value: str) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(value, encoding="utf-8")


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] != "notifications":
        print("Function not found.", file=sys.stderr)
        return 1
    method = argv[1]
    if method in ("isDnd", "dndState"):
        if method == "dndState":
            print("Function not found.")
            return 1
        print(read_state())
        return 0
    if method == "setDnd":
        if len(argv) < 3:
            print("Too few arguments provided.", file=sys.stderr)
            return 1
        value = "on" if argv[2].lower() in ("1", "true", "on", "yes") else "off"
        write_state(value)
        print(value)
        return 0
    if method == "toggleDnd":
        value = "off" if read_state() == "on" else "on"
        write_state(value)
        print(value)
        return 0
    print("Function not found.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
