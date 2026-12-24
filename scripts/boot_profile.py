"""One-shot pkexec helper. Expose read-only boot inputs until the session starts."""

import configparser
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

BASE = Path("/var/lib/waydroid")
CACHE = Path("/var/lib/polydroid-images")


def image(flavor):
    variant, _, version = flavor.partition("-")
    if variant not in ("VANILLA", "GAPPS") or version not in (
        "",
        "17.1",
        "18.1",
        "20.0",
    ):
        raise ValueError("Édition inconnue")
    folder = CACHE / flavor
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "system.img"
    if not target.is_file():
        url = f"https://ota.waydro.id/system/lineage/waydroid_x86_64/{variant}.json"
        with urllib.request.urlopen(url, timeout=30) as reply:
            item = next(
                r
                for r in json.load(reply)["response"]
                if not version or r["version"] == version
            )
        if not item["url"].startswith("https://sourceforge.net/projects/waydroid/"):
            raise ValueError("Source OTA inconnue")
        with tempfile.TemporaryFile(dir=folder) as archive:
            with urllib.request.urlopen(item["url"], timeout=120) as reply:
                shutil.copyfileobj(reply, archive)
            archive.seek(0)
            if hashlib.file_digest(archive, "sha256").hexdigest() != item["id"]:
                raise ValueError("Archive OTA invalide")
            with zipfile.ZipFile(archive) as z, z.open("system.img") as src:
                with (folder / "new.img").open("wb") as out:
                    shutil.copyfileobj(src, out)
            (folder / "new.img").replace(target)
    vendor = folder / "vendor.img"
    if not vendor.exists():
        vendor.symlink_to(BASE / "images/vendor.img")
    return folder


def properties(device):
    lines = []
    for key in ("brand", "manufacturer", "model", "device", "product"):
        value = device[key]
        if not re.fullmatch(r"[a-zA-Z0-9._ -]{1,32}", value):
            raise ValueError("Profil invalide")
        name = "name" if key == "product" else key
        for prefix in ("ro.product.", "ro.product.waydroid."):
            lines.append(f"{prefix}{name}={value}")
    return lines


def extra_properties(hardware, clean):
    fields = {
        "board": "ro.product.board",
        "soc_model": "ro.soc.model",
        "soc_manufacturer": "ro.soc.manufacturer",
    }
    lines = []
    for key, value in hardware.items():
        if not re.fullmatch(r"[a-zA-Z0-9._ -]{1,48}", value):
            raise ValueError("Matériel invalide")
        lines.append(fields[key] + "=" + value)
    if clean:
        lines.extend(
            [
                "ro.product.cpu.abilist=x86_64,x86",
                "ro.product.cpu.abilist32=x86",
                "ro.product.cpu.abilist64=x86_64",
                "ro.dalvik.vm.native.bridge=0",
                "ro.enable.native.bridge.exec=0",
                "ro.vendor.enable.native.bridge.exec=0",
                "ro.vendor.enable.native.bridge.exec64=0",
            ]
        )
    return lines


@contextlib.contextmanager
def mounted(profile):
    os.environ.clear()
    os.environ["PATH"] = "/usr/bin"
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(BASE / "waydroid.cfg")
    variant = profile["os"]
    with (
        tempfile.TemporaryDirectory(dir="/run") as tmp,
        contextlib.ExitStack() as stack,
    ):

        def expose(name, contents):
            src = Path(tmp) / name
            dst = BASE / name
            src.write_text(contents)
            src.chmod(0o644)
            subprocess.run(["mount", "--bind", src, dst], check=True)
            stack.callback(subprocess.run, ["umount", "-l", dst], check=True)
            subprocess.run(["mount", "-o", "remount,bind,ro", dst], check=True)

        if variant != "host":
            if variant == "custom" or re.fullmatch("rom-[a-z0-9_-]{1,48}", variant):
                folder = CACHE / variant
                if (
                    folder.is_symlink()
                    or folder.stat().st_uid
                    or folder.stat().st_mode & 0o022
                ):
                    raise ValueError("Dossier d’image non protégé")
                for name in ("system.img", "vendor.img"):
                    path = folder / name
                    if (
                        not path.is_file()
                        or path.is_symlink()
                        or path.stat().st_uid
                        or path.stat().st_mode & 0o022
                    ):
                        raise ValueError(
                            "Images personnalisées root manquantes ou non protégées"
                        )
            else:
                folder = image(variant)
            cfg["waydroid"]["images_path"] = str(folder)
        clean = profile.get("clean", False) or variant != "host"
        if clean:
            cfg["waydroid"]["mount_overlays"] = "False"
            import io

            output = io.StringIO()
            cfg.write(output)
            expose("waydroid.cfg", output.getvalue())
        lines = extra_properties(
            profile.get("hardware", {}),
            clean and variant != "custom" and not variant.startswith("rom-"),
        )
        if profile.get("device"):
            lines.extend(properties(profile["device"]))
        if lines:
            keys = {line.split("=")[0] for line in lines}
            old = (BASE / "waydroid_base.prop").read_text().splitlines()
            expose(
                "waydroid_base.prop",
                "\n".join([x for x in old if x.split("=")[0] not in keys] + lines)
                + "\n",
            )
        yield


def main(profile):
    with mounted(profile):
        print("ready", flush=True)
        select.select([sys.stdin], [], [], 100)


if __name__ == "__main__":
    try:
        main(json.loads(sys.argv[1]))
    except Exception as error:
        sys.exit(str(error))
