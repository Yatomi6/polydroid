"""Version 3 local operations shared by the interface and the agent CLI."""

from pathlib import Path
import json, re, os, subprocess, shutil, urllib.parse
from . import android, studio, store, library, fleet
from .studio import require, adb_run
from .util import atomic_write_json, read_json, ensure_private_dir


def limits(e, i, kind, config):
    args = dict(config, instance=i, kind=kind)
    if kind == "network" and config.get("denyApps"):
        prefix = studio.connect(e)
        listing = android.shell(prefix, "pm", "list", "packages", "-U")
        uids = dict(re.findall(r"package:([\w.]+)\s+uid:(\d+)", listing))
        args["blocked"] = [
            int(uids[android.package(pkg)])
            for pkg in config["denyApps"].split()
            if pkg in uids
        ]
        require(
            len(args["blocked"]) == len(config["denyApps"].split()),
            "Un paquet à bloquer est introuvable.",
        )
    check = studio.session_guard(e, i)
    check()
    proc = subprocess.run(
        [
            "/usr/bin/pkexec",
            "/usr/bin/python3",
            "-I",
            str(studio.ROOT / "scripts/session_limits.py"),
            json.dumps(args),
        ],
        capture_output=True,
        timeout=160,
        text=True,
    )
    require(not proc.returncode, proc.stderr[-360:] or "Autorisation système annulée.")
    return proc.stdout


def shares(e, i, op, b):
    e._load_meta(i)
    db = e._inst_dir(i) / "shares.json"
    folders = read_json(db, [])
    if op == "share-add":
        folder = android.choose_file("Dossier local à associer", directory=True)
        require(
            folder.is_dir() and folder != Path.home() and folder != Path("/"),
            "Choisissez un sous-dossier.",
        )
        if str(folder) not in folders:
            folders.append(str(folder))
    if op == "share-drop":
        folders = [d for d in folders if library.key(d) != b["key"]]
    if op in ("share-add", "share-drop"):
        atomic_write_json(db, folders)
    if op in ("share-push", "share-pull", "share-list", "share-file"):
        location = next((x for x in folders if library.key(x) == b["key"]), None)
        require(location, "Choisissez un dossier enregistré.")
        local = Path(location)
        require(
            local.is_dir() and local.resolve() == local,
            "Dossier déplacé ou indisponible.",
        )
        if op == "share-list":
            return {
                "items": sorted(
                    [
                        dict(name=f.name, size=f.stat().st_size, dir=f.is_dir())
                        for f in local.iterdir()
                        if not f.is_symlink() and (f.is_file() or f.is_dir())
                    ],
                    key=lambda x: x["name"],
                )[:2000]
            }
        with e._exclusive("partage"):
            e.ensure_apps_running(i)
            studio.session_guard(e, i)()
            p = studio.connect(e)
            remote = android.path(b["path"])
            if op == "share-file":
                name = b["name"]
                require(
                    Path(name).name == name and name not in (".", ".."), "Nom interdit."
                )
                local = local / name
                require(local.is_file() and local.resolve() == local, "Fichier inconnu")
            if op in ("share-push", "share-file"):
                if local.is_dir():
                    require(
                        not any(x.is_symlink() for x in local.rglob("*")),
                        "Lien symbolique dans le dossier.",
                    )
                adb_run(p, "push", "--sync", str(local), remote + "/", timeout=900)
            else:
                target = local / PureName(remote)
                require(
                    not target.exists() and not target.is_symlink(),
                    "Ce nom existe déjà sur le PC.",
                )
                adb_run(p, "pull", remote, str(target), timeout=900)
    return {"folders": [{"key": library.key(x), "path": x} for x in folders]}


def PureName(location):
    return Path(location).name


def clip(e, i, op, b):
    with e._exclusive("presse-papiers"):
        e.ensure_apps_running(i)
        studio.session_guard(e, i)()
        p = studio.connect(e)
        remote = android.path(b["path"])
        if op == "clip-file":
            dest = ensure_private_dir(e.home / "Clipboard") / (
                os.urandom(4).hex() + "-" + Path(remote).name
            )
            adb_run(p, "pull", remote, str(dest), timeout=600)
            subprocess.run(
                ["wl-copy", "--type", "text/uri-list"],
                input=(dest.as_uri() + "\r\n").encode(),
                check=True,
                timeout=8,
            )
        else:
            data = subprocess.check_output(
                ["wl-paste", "--type", "text/uri-list", "--no-newline"], timeout=5
            ).decode()
            files = []
            for line in data.splitlines():
                url = urllib.parse.urlparse(line)
                require(
                    url.scheme == "file" and not url.netloc,
                    "Copiez des fichiers locaux depuis votre explorateur.",
                )
                f = Path(urllib.parse.unquote(url.path))
                require(
                    f.is_absolute() and f.is_file() and not f.is_symlink(),
                    "Fichier non disponible.",
                )
                files.append(str(f))
            require(0 < len(files) <= 50, "De 1 à 50 fichiers attendus.")
            adb_run(p, "push", *files, remote + "/", timeout=600)
        return {}


def dispatch(e, op, b):
    i = b.get("id")
    if op == "config":
        return dict(
            prefs=fleet.preferences(e),
            roms=fleet.catalog(e),
            components=studio.PACKAGES,
            reports=list(android.REPORTS),
            screens=list(android.SCREENS),
            cpu=os.cpu_count(),
            analysis=store.ANALYZER.exists(),
            ocr=bool(shutil.which("tesseract")),
        )
    if op == "prefs":
        with e._exclusive("préférences"):
            return {"prefs": fleet.save_preferences(e, b["data"])}
    if op == "batch":
        return fleet.batch(e, b)
    if op == "clone":
        return fleet.clone(e, i, b)
    if op == "search":
        return store.search(e, b)
    if op == "sync":
        return store.sync(e, b.get("source") or store.repo(e))
    if op == "inventory":
        return store.inventory(e)
    if op == "inspect":
        return {"info": store.inspect(e, b["file"])}
    if op == "fetch":
        f = store.fetch(e, b)
        if b.get("use"):
            library.use(e, i, {"id": f["id"], "install": b.get("install") is True})
        return {"file": f}
    if op == "bundle":
        return store.archive_install(e, i, b)
    if op == "apply-defaults":
        prefs = fleet.preferences(e)
        errors = []
        for iid in b["ids"]:
            meta = e._load_meta(iid)
            studio.handle(
                e, iid, "save", {**meta.get("studio", {}), **prefs["defaults"]}
            )
            errors.extend(fleet.enqueue(e, iid, prefs["preinstall"]))
        return dict(errors=errors)
    if op == "queue-batch":
        errors = []
        for file in b["files"]:
            try:
                library.use(e, i, {"id": file, "install": b.get("install") is True})
            except Exception as exc:
                errors.append(str(exc))
        return dict(errors=errors)
    if op == "progress":
        return dict(progress=read_json(e._inst_dir(i) / "run.json", {}))
    if op in ("resources", "network"):
        with e._exclusive(op):
            meta = e.ensure_apps_running(i)
            return {"text": limits(e, i, op, meta.get("studio", {}).get(op, {}))}
    if op == "shares" or op.startswith("share-"):
        return shares(e, i, op, b)
    if op in ("clip-file", "paste-files"):
        return clip(e, i, op, b)
    if op == "download-screen":
        with e._exclusive("capture"):
            e.ensure_apps_running(i)
            studio.session_guard(e, i)()
            p = studio.connect(e)
            dest = android.choose_file("Enregistrer dans un dossier", directory=True)
            name = "PolyDroid-" + os.urandom(4).hex()
            if b.get("video"):
                remote = "/sdcard/" + name + ".mp4"
                android.shell(
                    p,
                    "screenrecord",
                    "--time-limit",
                    studio.number(b["seconds"], 1, 120),
                    remote,
                    timeout=135,
                )
                adb_run(p, "pull", remote, str(dest / (name + ".mp4")), timeout=100)
                android.shell(p, "rm", remote)
            else:
                from .automation import screenshot

                with (dest / (name + ".png")).open("xb") as f:
                    f.write(screenshot(p))
            return {"text": str(dest)}
    return android.execute(e, i, op, b)
