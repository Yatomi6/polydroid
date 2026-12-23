"""Read public Google Play France listings without credentials or APK downloads."""

import hashlib
import html
import re
import subprocess
import threading
import time
from functools import lru_cache
from urllib.parse import urlencode

LINK = re.compile(
    r'<a\b[^>]*?\bhref="/store/apps/details\?id=([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)(?:&[^"]*)?"[^>]*>'
)
IMAGE = re.compile(
    r'<img\b[^>]*?src="(https://play-lh\.googleusercontent\.com/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+)=s\d+[^"]*"'
)
RATING = re.compile(r'aria-label="([0-5](?:[,.]\d)?)\s*étoile')
SLOTS = threading.BoundedSemaphore(4)
ICONS = {}
LOCK = threading.Lock()


def parse(page):
    results = {}
    anchors = list(LINK.finditer(page))
    for n, match in enumerate(anchors):
        pkg = match[1]
        if pkg in results:
            continue
        end = anchors[n + 1].start() if n + 1 < len(anchors) else len(page)
        card = page[match.end() : min(end, match.end() + 12000)]
        if not card.startswith("</a>"):
            card = card.split("</a>", 1)[0]
        labels = [
            html.unescape(t).strip()
            for t in re.findall(r">([^<>]+)<", card)
            if t.strip()
        ]
        if not labels:
            continue
        name = labels[0][:180]
        author = (
            labels[1][:140]
            if len(labels) > 1 and not re.fullmatch(r"[0-5](?:[.,]\d)?|star", labels[1])
            else ""
        )
        rating = RATING.search(card)
        image = IMAGE.search(card)
        icon = {}
        if image:
            url = image[1] + "=w128"
            key = hashlib.sha256(url.encode()).hexdigest()
            icon = {"play": key, "url": url}
        results[pkg] = dict(
            name=name,
            package=pkg,
            author=author,
            summary=author,
            icon=icon,
            external=True,
            categories=["Google Play"] + ([rating[1] + " ★"] if rating else []),
        )
    return list(results.values())


def request(url, limit):
    with SLOTS:
        return subprocess.run(
            [
                "curl",
                "-q",
                "-fsSL",
                "--proto",
                "=https",
                "--max-filesize",
                str(limit),
                "--max-time",
                "9",
                url,
            ],
            capture_output=True,
            check=True,
            timeout=11,
        ).stdout


@lru_cache(maxsize=96)
def lookup(query, period):
    route = (
        "search?" + urlencode({"q": query, "c": "apps", "hl": "fr", "gl": "FR"})
        if query
        else "apps?hl=fr&gl=FR"
    )
    page = request("https://play.google.com/store/" + route, 8 * 1024**2).decode(
        errors="replace"
    )
    apps = parse(page)
    if not apps and (
        "/store/apps/details?id=" in page or "play.google.com" not in page or not query
    ):
        raise ValueError("Format indisponible")
    return apps


def search(query):
    apps = lookup(query, int(time.monotonic() // 300))
    with LOCK:
        for app in apps:
            ref = app["icon"]
            if ref:
                ICONS[ref["play"]] = ref["url"]
        while len(ICONS) > 4096:
            ICONS.pop(next(iter(ICONS)))
    return apps


@lru_cache(maxsize=192)
def image(key):
    with LOCK:
        url = ICONS.get(key)
    if not url:
        raise ValueError("Icône inconnue")
    raw = request(url, 512 * 1024)
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return raw, "image/png"
    if raw.startswith(b"\xff\xd8\xff"):
        return raw, "image/jpeg"
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        return raw, "image/webp"
    raise ValueError("Image invalide")
