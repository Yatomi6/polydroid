"""Profiles, batch creation, offline copying and elapsed runtime."""

import copy
import datetime
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from . import library, studio
from .util import atomic_write_json, read_json
from .studio import require


def elapsed(start):
    try:
        return max(
            0, int(time.time() - datetime.datetime.fromisoformat(start).timestamp())
        )
    except (ValueError, TypeError):
        return 0


def preferences(e):
    return read_json(
        e.home / "preferences.json",
        dict(defaults={}, favorites=[], groups={}, labels={}, preinstall=[]),
    )


def save_preferences(e, data):
    require(
        isinstance(data, dict)
        and set(data)
        <= set(("defaults", "favorites", "groups", "labels", "preinstall", "newRoot")),
        "Paramètres inconnus.",
    )
    old = preferences(e)
    old.update(data)
    require(
        old.get("newRoot", "inherit") in ("clean", "magisk", "inherit"),
        "Niveau de root inconnu.",
    )
    for k in ("favorites", "preinstall"):
        require(
            isinstance(old[k], list)
            and all(
                isinstance(s, str) and re.fullmatch("[a-f0-9]{24}", s) for s in old[k]
            ),
            "Liste APK invalide",
        )
    require(
        isinstance(old["groups"], dict)
        and all(
            isinstance(v, list) and all(isinstance(x, str) for x in v)
            for v in old["groups"].values()
        ),
        "Groupes invalides",
    )
    require(
        isinstance(old["labels"], dict) and isinstance(old["defaults"], dict),
        "Format invalide.",
    )
    atomic_write_json(e.home / "preferences.json", old)
    return old


def catalog(e):
    base = Path("/var/lib/polydroid-images")
    label = e.runtime.image_label()
    rows = [
        dict(
            id="host",
            system="LineageOS" if "Lineage" in label else "Image personnalisée",
            version="Installée",
            services="Google Apps" if "GAPPS" in label else "Aucun",
            title="Système du PC · " + label,
            ready=True,
            arm="libndk_translation"
            in (e.runtime.workdir / "waydroid_base.prop").read_text()
            if (e.runtime.workdir / "waydroid_base.prop").is_file()
            else False,
        )
    ]
    for variant, service in [("VANILLA", "Aucun"), ("GAPPS", "Google Apps")]:
        rows.append(
            dict(
                id=variant,
                system="LineageOS",
                version="OTA",
                services=service,
                title="LineageOS · " + variant,
                ready=True,
                arm=False,
            )
        )
    for version, android in [("20.0", "13"), ("18.1", "11"), ("17.1", "10")]:
        for flavor in ("VANILLA", "GAPPS"):
            rows.append(
                dict(
                    id=flavor + "-" + version,
                    system="LineageOS",
                    version=android,
                    services="Aucun" if flavor == "VANILLA" else "Google Apps",
                    title="LineageOS " + version + " · " + flavor,
                    ready=True,
                    arm=False,
                )
            )
    folders = [base / "custom"]
    if base.is_dir():
        folders.extend(
            x
            for x in base.iterdir()
            if x.is_dir() and re.fullmatch("rom-[a-z0-9_-]{1,48}", x.name)
        )
    for folder in folders:
        info = read_json(folder / "profile.json", {})
        if not isinstance(info, dict):
            continue
        ready = all((folder / name).is_file() for name in ("system.img", "vendor.img"))
        rows.append(
            dict(
                id=folder.name,
                system=str(info.get("system", "Image personnalisée")),
                title=str(info.get("name", folder.name)),
                version=str(info.get("version", "Locale")),
                services=str(info.get("services", "Aucun")),
                arm=bool(info.get("arm")),
                ready=ready,
            )
        )
    for kind in ("AOSP", "Android TV", "Halcyon"):
        if not any(r["system"] == kind for r in rows):
            rows.append(
                dict(
                    id="",
                    system=kind,
                    title=kind,
                    version="Locale",
                    services="Aucun",
                    ready=False,
                    arm=False,
                )
            )
    return rows


def enqueue(e, i, items):
    errors = []
    for f in dict.fromkeys(items):
        try:
            library.use(e, i, {"id": f})
        except Exception as exc:
            errors.append(str(exc))
    return errors


def batch(e, b):
    count = b.get("count", 1)
    studio.number(count, 1, 16)
    names = [
        b["name"].strip() + (f" {k + 1:02}" if count > 1 else "") for k in range(count)
    ]
    old = e._load_all_meta()
    from .engine import MAX_INSTANCES

    require(
        all(
            n
            and len(n) <= 40
            and n.casefold() not in {x["name"].casefold() for x in old}
            for n in names
        )
        and len(old) + count <= MAX_INSTANCES,
        "Nom déjà utilisé, trop long ou limite de sessions atteinte.",
    )
    prefs = preferences(e)
    settings = {**prefs["defaults"], **b.get("profile", {})}
    if settings.get("os", "host") == "host":
        settings.setdefault("root", prefs.get("newRoot", "inherit"))
    ids = []
    errors = []
    for name in names:
        try:
            meta = e.create_instance(name, profile=settings)
            ids.append(meta["id"])
            errors.extend(
                enqueue(e, meta["id"], b.get("packages", prefs["preinstall"]))
            )
        except Exception as err:
            if not ids:
                raise
            errors.append(str(err))
            break
    return dict(ids=ids, errors=errors)


def clone(e, i, b):
    from .engine import ApiError

    mode = b.get("mode")
    require(mode in ("full", "template", "apps"), "Mode de copie invalide.")
    original = e._load_meta(i)
    require(not e._is_locked(i), "Arrêtez la session source.")
    require(not e.runtime.status().get("running"), "Arrêtez Waydroid avant de cloner.")
    fresh = e.create_instance(
        b["name"], original["color"], original["notes"] if mode == "full" else ""
    )
    target = fresh["id"]
    with e._exclusive("clonage"):
        require(not e._is_locked(target), "Session cible occupée.")
        try:
            e._reconcile()
            require(
                not e._is_locked(i) and not e.runtime.status().get("running"),
                "Arrêtez Waydroid avant de cloner.",
            )
            original = e._load_meta(i)
            fresh["studio"] = copy.deepcopy(original.get("studio", {}))
            fresh["settings"] = copy.deepcopy(original["settings"])
            fresh["settings"]["auto_rotate"] = False
            src = e._inst_dir(i)
            dst = e._inst_dir(target)
            count = 0
            if mode != "full":
                fresh["studio"].pop("accounts", None)
            if mode == "full":
                with tempfile.TemporaryDirectory(dir=dst) as d:
                    copyto = Path(d) / "xdg"
                    require(
                        (src / "xdg").resolve() == src / "xdg" and dst.resolve() == dst,
                        "Dossier de données redirigé.",
                    )
                    command = [
                        "/usr/bin/cp",
                        "-a",
                        "--reflink=auto",
                        "-T",
                        str(src / "xdg"),
                        str(copyto),
                    ]
                    guarded = (e._data_dir(i) / "system").exists() or any(
                        x.lstat().st_uid != os.getuid()
                        for x in e._data_dir(i).iterdir()
                    )
                    if guarded:
                        command.insert(0, "/usr/bin/pkexec")
                    result = subprocess.run(command, capture_output=True, timeout=3600)
                    require(
                        result.returncode == 0,
                        "Copie incomplète. Vérifiez les permissions et l’espace disponible. "
                        + result.stderr.decode(errors="replace")[-180:],
                    )
                    shutil.rmtree(dst / "xdg")
                    copyto.rename(dst / "xdg")
                fresh["os_locked"] = bool(
                    original.get("last_started_at") or original.get("os_locked")
                )
                if (src / "apps_cache.json").is_file():
                    shutil.copy2(src / "apps_cache.json", dst)
            if mode in ("apps", "full"):
                if (src / "pending").exists():
                    shutil.copytree(
                        src / "pending",
                        studio.queue_path(e, target),
                        dirs_exist_ok=True,
                        symlinks=True,
                    )
            if mode == "apps":
                fresh["studio"].pop("accounts", None)
                fresh["studio"].pop("macros", None)
                appdir = e._data_dir(i) / "app"
                if appdir.exists():
                    for base in list(appdir.glob("*/*/base.apk")) + list(
                        appdir.glob("*/base.apk")
                    ):
                        if not base.is_file() or base.resolve() != base:
                            continue
                        name = base.parent.name.split("-")[0]
                        if not re.fullmatch(r"[\w.]+", name):
                            continue
                        apks = [
                            f for f in base.parent.glob("*.apk") if f.resolve() == f
                        ]
                        if len(apks) > 1:
                            with zipfile.ZipFile(
                                studio.queue_path(e, target) / (name + ".apks"), "w"
                            ) as archive:
                                for apk in apks:
                                    archive.write(apk, apk.name)
                        else:
                            shutil.copyfile(
                                base, studio.queue_path(e, target) / (name + ".apk")
                            )
                        count += 1
                require(
                    count or any(studio.queue_path(e, target).iterdir()),
                    "Aucun APK utilisateur lisible. Utilisez un groupe de la bibliothèque.",
                )
            if (src / "wallpaper.jpg").is_file():
                shutil.copy2(src / "wallpaper.jpg", dst)
            e._save_meta(fresh)
            return {"id": target, "packages": count}
        except Exception as err:
            # Never recursively erase a partially copied protected Android tree.
            rejected = e.home / (".incomplete-" + target)
            e._inst_dir(target).rename(rejected)
            shutil.rmtree(rejected, ignore_errors=True)
            raise ApiError(400, "clone_failed", str(err)) from err
