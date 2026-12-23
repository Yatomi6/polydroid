"""Generate searchable presets from the MIT-licensed Android Trackers database."""

import json
from pathlib import Path
import re
import urllib.request

ROOT = Path(__file__).resolve().parents[1] / "web"
URL = "https://raw.githubusercontent.com/androidtrackers/certified-android-devices/master/"


def build(data):
    result = {}
    for brand, entries in data.items():
        if not re.fullmatch(r"[a-zA-Z0-9 ._-]{1,32}", brand):
            continue
        rows = set()
        for row in entries:
            model, code = row["model"].strip(), row["device"].lower()
            if re.fullmatch(r"[a-zA-Z0-9 ._-]{1,32}", model) and re.fullmatch(
                r"[a-z0-9_]{1,32}", code
            ):
                rows.add((row["name"] or model, model, code))
        if rows:
            result[brand] = sorted(rows)
    return result


if __name__ == "__main__":
    with urllib.request.urlopen(URL + "by_brand.json", timeout=60) as f:
        devices = build(json.load(f))
    with urllib.request.urlopen(URL + "LICENSE", timeout=30) as f:
        (ROOT / "devices-LICENSE.txt").write_bytes(f.read())
    (ROOT / "devices.json").write_text(
        json.dumps(devices, ensure_ascii=False, separators=(",", ":")) + "\n"
    )
    print(len(devices), sum(map(len, devices.values())))
