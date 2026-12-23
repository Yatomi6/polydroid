"""Waydroid 1.6 clipboard adapter, loaded only by the session process."""

import os
import subprocess

MODE = os.environ.get("POLYDROID_CLIPBOARD")
if MODE not in ("yes", "import", "export"):
    raise ImportError("Clipboard sharing disabled for this session")


def copy(value):
    if MODE == "import":
        return
    subprocess.run(
        ["wl-copy", "--type", "text/plain;charset=utf-8"],
        input=value.encode(),
        timeout=3,
        check=True,
    )


def paste():
    if MODE == "export":
        return ""
    return subprocess.check_output(
        ["wl-paste", "--no-newline", "--type", "text"], timeout=3
    ).decode("utf-8", "replace")
