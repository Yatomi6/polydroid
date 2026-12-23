"""Private source directories. Only the local chooser can register a path."""

import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import zipfile

from .util import atomic_write_json, human_bytes, read_json
from .studio import handle, require


def key(path):
    return hashlib.sha256(os.fsencode(path)).hexdigest()[:24]


def sources(e):
    return read_json(e.home / "sources.json", [])


def scan(e):
    folders, files = [], {}
    for location in sources(e) + (
        [str(e.home / "apk-vault")] if (e.home / "apk-vault").is_dir() else []
    ):
        path = Path(location)
        item = dict(
            vault=path == e.home / "apk-vault",
            id=key(path),
            path=str(path),
            count=0,
            available=False,
        )
        folders.append(item)
        try:
            if path.is_symlink():
                continue
            for f in path.iterdir():
                if f.suffix.lower() not in (".apk", ".xapk", ".apks", ".apkm"):
                    continue
                try:
                    info = f.lstat()
                except OSError:
                    continue
                if stat.S_ISREG(info.st_mode):
                    identifier = key(
                        f"{f}:{info.st_ino}:{info.st_mtime_ns}:{info.st_size}"
                    )
                    files[identifier] = dict(
                        id=identifier,
                        name=f.name,
                        folder=item["id"],
                        size=human_bytes(info.st_size),
                    )
                    item["count"] += 1
            item["available"] = True
        except OSError:
            continue
    return dict(
        folders=folders,
        files=sorted(files.values(), key=lambda x: x["name"].casefold()),
    )


def library(e, op, body):
    if op == "list":
        return scan(e)
    if op == "choose":
        require(shutil.which("zenity"), "Installez Zenity pour choisir un dossier.")
        result = subprocess.run(
            [
                "zenity",
                "--file-selection",
                "--directory",
                "--title=Choisir un dossier d’APK",
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode == 1:
            return scan(e)
        require(
            result.returncode == 0 and result.stdout.strip(),
            "Sélecteur de dossier indisponible.",
        )
        selected = Path(result.stdout.rstrip("\n")).resolve(strict=True)
        require(selected.is_dir(), "Dossier invalide")
    with e._exclusive("bibliothèque"):
        paths = sources(e)
        if op == "choose":
            if str(selected) not in paths:
                paths.append(str(selected))
        elif op == "forget":
            paths = [p for p in paths if key(p) != body.get("id")]
        else:
            require(False, "Commande de bibliothèque inconnue.")
        atomic_write_json(e.home / "sources.json", paths)
    return scan(e)


def use(e, i, body):
    e._load_meta(i)
    snapshot = scan(e)
    item = next((f for f in snapshot["files"] if f["id"] == body.get("id")), None)
    require(item, "Fichier modifié ou introuvable. Actualisez la bibliothèque.")
    folder = next(f for f in snapshot["folders"] if f["id"] == item["folder"])
    path = Path(folder["path"]) / item["name"]
    require(
        path.suffix.lower() == ".apk",
        "Utilisez le sélecteur de parties de la bibliothèque.",
    )
    tmp = e.new_upload_path(i)
    try:
        with os.fdopen(
            os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
        ) as src:
            info = os.fstat(src.fileno())
            require(
                stat.S_ISREG(info.st_mode)
                and info.st_size <= 2 * 1024**3
                and key(f"{path}:{info.st_ino}:{info.st_mtime_ns}:{info.st_size}")
                == item["id"],
                "APK modifié ou trop grand.",
            )
            try:
                with zipfile.ZipFile(src) as z:
                    require("AndroidManifest.xml" in z.namelist(), "Manifeste absent.")
            except zipfile.BadZipFile:
                require(False, "APK illisible.")
            src.seek(0)
            with tmp.open("xb") as dest:
                shutil.copyfileobj(src, dest)
        if body.get("install") is True:
            return e.install_apk(i, tmp, path.name)
        return handle(e, i, "queue", {"name": path.name}, tmp)
    finally:
        tmp.unlink(missing_ok=True)
