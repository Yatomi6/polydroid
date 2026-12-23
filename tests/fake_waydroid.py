#!/usr/bin/env python3
"""Faux binaire Waydroid pour les tests et les captures de démonstration.

Il reproduit le strict nécessaire des commandes publiques utilisées par
PolyDroid, avec un état stocké dans $FAKE_WAYDROID_STATE.
"""

from __future__ import annotations

import json
import os
import re
import signal
import sys
import time
from pathlib import Path

STATE_DIR = Path(os.environ.get("FAKE_WAYDROID_STATE") or "/tmp/polydroid-fake-waydroid")
SESSION_FILE = STATE_DIR / "session.json"
UI_FILE = STATE_DIR / "ui_count.txt"
LAUNCH_FILE = STATE_DIR / "launches.log"
VERSION = os.environ.get("FAKE_WAYDROID_VERSION", "1.6.3")


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def read_session() -> dict | None:
    try:
        data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("running") else None
    except (OSError, ValueError):
        return None


def default_apps() -> list[dict]:
    return [
        {"name": "Paramètres", "package": "com.android.settings", "categories": ["Système"]},
        {"name": "Horloge", "package": "com.android.deskclock", "categories": ["Outils"]},
        {"name": "Galerie", "package": "com.android.gallery3d", "categories": ["Médias"]},
    ]


def cmd_status() -> int:
    session = read_session()
    if session:
        print("Session:\tRUNNING")
        print("Container:\tRUNNING")
        print("Vendor type:\tMAINLINE")
        print(f"IP address:\t{session.get('ip', '192.168.240.2')}")
        print("Session user:\tdemo(1000)")
        print(f"Wayland display:\t{session.get('wayland', 'wayland-1')}")
    else:
        print("Session:\tSTOPPED")
        print("Vendor type:\tMAINLINE")
    return 0


def cmd_session_start() -> int:
    if read_session():
        print("Session is already running", file=sys.stderr)
        return 1
    if os.environ.get("FAKE_WAYDROID_FAIL_START") == "1":
        print("fake waydroid: simulated boot failure", file=sys.stderr)
        return 1
    delay = float(os.environ.get("FAKE_WAYDROID_DELAY", "0.15"))
    time.sleep(delay)
    session = {
        "running": True,
        "pid": os.getpid(),
        "xdg": os.environ.get("XDG_DATA_HOME", ""),
        "wayland": os.environ.get("WAYLAND_DISPLAY", "wayland-1"),
        "ip": "192.168.240.2",
        "apps": default_apps(),
    }
    write_json(SESSION_FILE, session)

    running = True

    def cleanup(*_args) -> None:
        nonlocal running
        running = False
        try:
            current = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
            if current.get("pid") == os.getpid():
                SESSION_FILE.unlink()
        except (OSError, ValueError):
            pass

    def on_term(*_args) -> None:
        cleanup()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGINT, on_term)
    signal.signal(signal.SIGHUP, on_term)
    try:
        while running:
            session = read_session()
            if not session or session.get("pid") != os.getpid():
                break
            time.sleep(0.1)
    finally:
        cleanup()
    return 0


def cmd_session_stop() -> int:
    session = read_session()
    if session:
        try:
            SESSION_FILE.unlink()
        except OSError:
            pass
        print("Session stopped")
    else:
        print("Session is not running", file=sys.stderr)
    return 0


def cmd_app_list() -> int:
    session = read_session()
    if not session:
        print("WayDroid session is stopped", file=sys.stderr)
        return 1
    for app in session.get("apps", []):
        print("Name: " + app["name"])
        print("packageName: " + app["package"])
        print("categories:")
        for cat in app.get("categories", []):
            print("\t" + cat)
    return 0


def cmd_app_install(apk: str) -> int:
    session = read_session()
    if not session:
        print("WayDroid session is stopped", file=sys.stderr)
        return 1
    path = Path(apk)
    try:
        if path.read_bytes()[:4] != b"PK\x03\x04":
            raise ValueError("not a zip")
    except (OSError, ValueError) as exc:
        print(f"Failed to install: {exc}", file=sys.stderr)
        return 1
    stem = re.sub(r"[^A-Za-z0-9 ]+", " ", path.stem).strip() or "Application"
    package = "org.polydroid.demo." + re.sub(r"[^a-z0-9]", "", stem.lower() or "app")
    apps = [a for a in session.get("apps", []) if a["package"] != package]
    apps.append({"name": stem, "package": package, "categories": ["Installée"]})
    session["apps"] = apps
    write_json(SESSION_FILE, session)
    print(f"[INFO] Installed {package}")
    return 0


def cmd_app_launch(package: str) -> int:
    session = read_session()
    if not session:
        print("WayDroid session is stopped", file=sys.stderr)
        return 1
    if not any(a["package"] == package for a in session.get("apps", [])):
        print(f"Package {package} not found", file=sys.stderr)
        return 1
    with open(LAUNCH_FILE, "a", encoding="utf-8") as fh:
        fh.write(package + "\n")
    print(f"Starting {package}")
    return 0


def cmd_app_remove(package: str) -> int:
    session = read_session()
    if not session:
        print("WayDroid session is stopped", file=sys.stderr)
        return 1
    apps = [a for a in session.get("apps", []) if a["package"] != package]
    if len(apps) == len(session.get("apps", [])):
        print(f"Package {package} not found", file=sys.stderr)
        return 1
    session["apps"] = apps
    write_json(SESSION_FILE, session)
    print(f"Removed {package}")
    return 0


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: waydroid ...", file=sys.stderr)
        return 2
    if argv[0] in ("--version", "-V"):
        print(VERSION)
        return 0
    cmd = argv[0]
    if cmd == "status":
        return cmd_status()
    if cmd == "session":
        sub = argv[1] if len(argv) > 1 else ""
        if sub == "start":
            return cmd_session_start()
        if sub == "stop":
            return cmd_session_stop()
        return 0
    if cmd == "show-full-ui":
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        count = 0
        try:
            count = int(UI_FILE.read_text().strip())
        except (OSError, ValueError):
            pass
        UI_FILE.write_text(str(count + 1), encoding="utf-8")
        return 0
    if cmd == "app":
        sub = argv[1] if len(argv) > 1 else ""
        if sub == "list":
            return cmd_app_list()
        if sub == "install" and len(argv) > 2:
            return cmd_app_install(argv[2])
        if sub == "launch" and len(argv) > 2:
            return cmd_app_launch(argv[2])
        if sub == "remove" and len(argv) > 2:
            return cmd_app_remove(argv[2])
        return 2
    if cmd == "prop":
        return 0
    if cmd == "container":
        return 0
    print(f"fake waydroid: commande non gérée : {' '.join(argv)}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
