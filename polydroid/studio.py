"""Per-instance device profiles, provisioning and cancellable input sequences."""

import base64
import contextlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import zipfile

from .identity import validate_identity
from .util import ensure_private_dir

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("manufacturer", "brand", "model", "product", "device")
PACKAGES = (
    "com.android.camera2",
    "org.lineageos.aperture",
    "com.android.calendar",
    "com.android.contacts",
    "com.android.deskclock",
    "com.android.email",
    "com.android.gallery3d",
    "com.android.music",
    "com.android.calculator2",
    "com.android.soundrecorder",
    "com.android.vending",
    "com.google.android.gms",
    "com.android.browser",
    "org.lineageos.jelly",
    "org.lineageos.eleven",
    "org.lineageos.recorder",
    "com.android.chrome",
)
JOBS = {}
LOCK = threading.Lock()


def require(condition, message):
    if not condition:
        from .engine import ApiError

        raise ApiError(400, "studio", message)


def number(n, low=0, high=16384):
    require(
        type(n) is int and low <= n <= high, f"Valeur attendue entre {low} et {high}"
    )
    return str(n)


def command(step):
    require(isinstance(step, dict), "Étape invalide")
    from . import automation

    kind = step.get("type")
    if kind in automation.ADVANCED:
        return automation.validate(step)
    if kind == "wait":
        return float(number(step.get("ms"), 1, 600000)) / 1000
    if kind == "key":
        key = step.get("key")
        require(
            isinstance(key, str) and re.fullmatch(r"[A-Z0-9_]{1,40}", key),
            "Touche invalide",
        )
        return ["input", "keyevent", "KEYCODE_" + key]
    require(kind in ("tap", "swipe", "hold"), "Geste inconnu")
    xy = [number(step.get(k)) for k in ("x", "y")]
    if kind == "tap":
        return ["input", "tap", *xy]
    end = xy if kind == "hold" else [number(step.get(k)) for k in ("x2", "y2")]
    return ["input", "swipe", *xy, *end, number(step.get("ms"), 1, 10000)]


def magisk_overlay(workdir):
    directory = workdir / "overlay/system/etc/init"
    try:
        return (
            (directory / "magisk/magisk").is_file()
            and "/sbin/magisk" in (directory / "bootanim.rc").read_text()
            and bool(
                re.search(
                    r"(?im)^mount_overlays\s*=\s*true\s*$",
                    (workdir / "waydroid.cfg").read_text(),
                )
            )
        )
    except OSError:
        return False


def validate(p, meta):
    require(isinstance(p, dict), "Profil invalide")
    require(
        p.get("os", "host") in ("host", "GAPPS", "VANILLA", "custom")
        or re.fullmatch(
            r"rom-[a-z0-9_-]{1,48}|(?:VANILLA|GAPPS)-(?:17\.1|18\.1|20\.0)",
            p.get("os", ""),
        ),
        "Image inconnue",
    )
    require(
        p.get("wallpaper", "android") in ("android", "default", "session"),
        "Choix de fond inconnu.",
    )
    root = p.get("root", "inherit")
    require(root in ("inherit", "clean", "magisk"), "Mode root inconnu.")
    require(
        root == "inherit" or p.get("os", "host") == "host",
        "Le mode root dépend des images alternatives.",
    )
    require(
        p.get("zygisk", "keep") in ("on", "off", "keep")
        and p.get("adbMode", "default") in ("root", "unroot", "default"),
        "Privilèges inconnus.",
    )
    require(
        p.get("windowMode", "unified") in ("unified", "separate"),
        "Mode de fenêtre inconnu.",
    )
    accounts = p.get("accounts", [])
    require(
        isinstance(accounts, list)
        and all(isinstance(a, str) and len(a) <= 254 for a in accounts),
        "Alias de compte incorrect.",
    )
    hardware = p.get("hardware", {})
    require(
        isinstance(hardware, dict)
        and all(
            k in ("board", "soc_model", "soc_manufacturer")
            and isinstance(v, str)
            and re.fullmatch(r"[a-zA-Z0-9._ -]{1,48}", v)
            for k, v in hardware.items()
        ),
        "Propriété matérielle invalide.",
    )
    if meta.get("last_started_at") or meta.get("os_locked"):
        require(
            p.get("os", "host") == meta.get("studio", {}).get("os", "host"),
            "Créez une session pour changer de système sans mélanger les données.",
        )
    require(
        p.get("clipMode", "no") in ("no", "import", "export", "yes"),
        "Presse-papiers invalide.",
    )
    for key in ("android", "resources", "network"):
        require(isinstance(p.get(key, {}), dict), "Profil invalide")
    for key in (
        "privateMode",
        "clipboard",
        "multi_windows",
        "reverse_scrolling",
        "suspend",
    ):
        if key in p:
            require(type(p[key]) is bool, "Option invalide")
    for key in ("width", "height", "dpi"):
        if p.get(key) is not None:
            number(p[key], 0, 960 if key == "dpi" else 9999)
            require(
                not p[key] or p[key] >= (100 if key == "dpi" else 240),
                "Dimension trop petite",
            )
    for key in ("fake_wifi", "fake_touch"):
        require(
            isinstance(p.get(key, ""), str)
            and re.fullmatch(r"[\w.,*]{0,91}", p.get(key, ""), re.ASCII),
            "Liste de paquets invalide",
        )
    if p.get("device") is not None:
        d = p["device"]
        require(
            isinstance(d, dict)
            and set(d) == set(FIELDS)
            and all(isinstance(v, str) for v in d.values()),
            "Appareil incomplet",
        )
        try:
            validate_identity({**meta["identity"], **d})
        except ValueError as ex:
            require(False, str(ex))
    components = p.get("components", {})
    require(
        isinstance(components, dict)
        and all(k in PACKAGES and type(v) is bool for k, v in components.items()),
        "Composant invalide",
    )
    macros = p.get("macros", [])
    require(isinstance(macros, list) and len(macros) <= 50, "50 macros maximum")
    for m in macros:
        require(
            isinstance(m, dict)
            and isinstance(m.get("name"), str)
            and 0 < len(m["name"]) <= 64,
            "Nom de macro invalide",
        )
        number(m.get("repeat"), 1, 999)
        require(
            isinstance(m.get("steps"), list) and len(m["steps"]) <= 500,
            "500 étapes maximum",
        )
        if m.get("relative"):
            ref = m.get("reference")
            require(
                isinstance(ref, list) and len(ref) == 2,
                "Résolution de référence absente.",
            )
            for v in ref:
                number(v, 1, 16384)
        for step in m["steps"]:
            command(step)
            if step["type"] == "jump":
                number(step["target"], 1, len(m["steps"]))
            if "otherwise" in step:
                number(step["otherwise"], 0, len(m["steps"]))
    return p


@contextlib.contextmanager
def boot(p):
    variant = p.get("os", "host")
    root = p.get("root", "inherit")
    if root == "magisk":
        require(
            magisk_overlay(Path("/var/lib/waydroid")),
            "Extension Magisk absente ou inactive sur cet hôte.",
        )
    if (
        variant == "host"
        and root != "clean"
        and not p.get("device")
        and not p.get("hardware")
    ):
        yield
        return
    from .admin import session

    args = dict(
        os=variant,
        device=p.get("device"),
        hardware=p.get("hardware", {}),
        clean=root == "clean",
    )
    with session.request("boot", args):
        yield


def check_storage(e, i):
    data = e._data_dir(i)
    for folder in (e._inst_dir(i), e._xdg_dir(i), data.parent, data):
        require(
            not folder.is_symlink() and not folder.is_mount(),
            "Dossier de session redirigé ou monté. Démarrage refusé.",
        )
    if not data.exists():
        return
    standard = (
        Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
        / "waydroid/data"
    )
    others = [e._data_dir(meta["id"]) for meta in e._load_all_meta() if meta["id"] != i]
    for other in [standard, *others]:
        require(
            not other.exists() or not data.samefile(other),
            "Données Android partagées. Démarrage refusé.",
        )


def privacy(e, i):
    if Path(e.runtime.binary).resolve() != Path("/usr/bin/waydroid").resolve():
        return
    session_guard(e, i)()
    result = subprocess.run(
        [
            "/usr/bin/python3",
            "-I",
            str(ROOT / "scripts/guest_privacy.py"),
            str(e._data_dir(i)),
        ],
        env=e.runtime._env(e._xdg_dir(i)),
        timeout=30,
        capture_output=True,
        text=True,
    )
    require(
        result.returncode == 0,
        "Confidentialité Android non confirmée. "
        + (result.stderr[-220:] or f"Code {result.returncode}"),
    )


def session_guard(e, i):
    """Match the container manager's live data directory, even after a UI restart."""
    if Path(e.runtime.binary).resolve() != Path("/usr/bin/waydroid").resolve():
        return lambda: None
    import dbus

    manager = dbus.Interface(
        dbus.SystemBus(private=True).get_object(
            "id.waydro.Container", "/ContainerManager"
        ),
        "id.waydro.ContainerManager",
    )
    expected = os.path.realpath(e._data_dir(i))

    def check():
        try:
            session = manager.GetSession(timeout=3)
        except dbus.DBusException:
            require(False, "Session Android indisponible")
        require(
            session.get("waydroid_data")
            and os.path.realpath(session["waydroid_data"]) == expected,
            "La session active ne correspond plus à cet appareil.",
        )

    return check


def connect(engine):
    adb = shutil.which("adb") or str(ROOT / "tools/platform-tools/adb")
    ip = engine.runtime.status().get("ip") or ""
    require(
        re.fullmatch(r"192\.168\.240\.\d{1,3}", ip),
        "Adresse du réseau Waydroid indisponible. Réessayez après le démarrage.",
    )
    require(Path(adb).is_file(), "Installez android-tools pour utiliser ADB.")
    target = ip + ":5555"
    subprocess.run([adb, "connect", target], capture_output=True, timeout=10)
    prefix = [adb, "-s", target]
    check = subprocess.run([*prefix, "get-state"], capture_output=True, timeout=6)
    require(
        check.stdout.strip() == b"device",
        "Autorisez le débogage ADB dans Android, puis réessayez.",
    )
    return prefix


def adb_run(prefix, *args, timeout=16):
    result = subprocess.run([*prefix, *args], capture_output=True, timeout=timeout)
    require(
        result.returncode == 0,
        (result.stderr or result.stdout).decode(errors="replace")[-240:] or "Échec ADB",
    )
    return result.stdout


def queue_path(e, i):
    return ensure_private_dir(e._inst_dir(i) / "pending")


def provision(e, meta):
    i = meta["id"]
    p = meta.get("studio", {})
    folder = queue_path(e, i)
    errors = []
    check = session_guard(e, i)
    for path in sorted(folder.glob("*.apk")):
        check()
        try:
            ok, msg = e.runtime.app_install(e._xdg_dir(i), path)
            if ok and "failed" not in msg.lower() and "error" not in msg.lower():
                path.unlink()
                e._log_locked(
                    "Installation envoyée · " + path.name, "apps", "info", meta=meta
                )
            else:
                errors.append(path.name + " " + msg[-180:])
        except Exception as exc:
            errors.append(str(exc))
    if (
        "dpi" in p
        or p.get("components")
        or p.get("android")
        or p.get("startShizuku")
        or any(folder.glob("*.apks"))
    ):
        check()
        prefix = connect(e)
        from . import android

        errors.extend(android.install_splits(e, i, prefix))
        if p.get("android"):
            android.settings(prefix, p["android"])
        if p.get("startShizuku"):
            try:
                android.shell(
                    prefix,
                    "sh",
                    "/sdcard/Android/data/moe.shizuku.privileged.api/start.sh",
                )
            except Exception:
                errors.append("Shizuku indisponible")
        if "dpi" in p:
            adb_run(prefix, "shell", "wm", "density", str(p["dpi"] or "reset"))
        for pkg, enabled in p.get("components", {}).items():
            try:
                adb_run(
                    prefix,
                    "shell",
                    "pm",
                    "enable" if enabled else "disable-user",
                    "--user",
                    "0",
                    pkg,
                )
            except Exception:
                errors.append(pkg + " indisponible")
    return errors


def after_start(e, meta):
    p = meta.get("studio", {})
    i = meta["id"]
    props = (
        "width",
        "height",
        "multi_windows",
        "suspend",
        "reverse_scrolling",
        "fake_touch",
        "fake_wifi",
    )
    protect = (
        p.get("privateMode", True)
        and Path(e.runtime.binary).resolve() == Path("/usr/bin/waydroid").resolve()
    )
    if (
        not protect
        and not any(
            k in p
            for k in (
                *props,
                "dpi",
                "components",
                "android",
                "startShizuku",
                "network",
                "resources",
                "zygisk",
                "adbMode",
            )
        )
        and not any(queue_path(e, i).glob("*.apk*"))
    ):
        return []
    check = session_guard(e, i)
    deadline = time.monotonic() + 100
    while time.monotonic() < deadline:
        check()
        try:
            proc = e.runtime.run(["prop", "get", "sys.boot_completed"], timeout=25)
        except subprocess.TimeoutExpired:
            continue
        if proc.stdout.strip() == "1":
            break
        time.sleep(1)
    else:
        return ["Android encore en démarrage. Relancez l’application des réglages."]
    errors = []
    if protect:
        try:
            privacy(e, i)
        except Exception as exc:
            errors.append(str(exc))
    for key in props:
        if key in p:
            value = (
                ""
                if type(p[key]) is int and not p[key]
                else str(p[key]).lower()
                if isinstance(p[key], bool)
                else str(p[key])
            )
            result = e.runtime.run(
                ["prop", "set", "persist.waydroid." + key, value], timeout=6
            )
            if result.returncode or "ERROR" in result.stderr:
                errors.append("Réglage refusé · " + key)
    from . import hub, android

    for kind in ("resources", "network"):
        if p.get(kind, {}).get("auto"):
            try:
                hub.limits(e, i, kind, p[kind])
            except Exception as exc:
                errors.append(str(exc))
    try:
        errors.extend(provision(e, meta))
    except Exception as exc:
        errors.append(str(exc))
    if p.get("zygisk") in ("on", "off") and p.get("root") == "magisk":
        try:
            prefix = connect(e)
            current = android.root(
                prefix,
                "magisk --sqlite \"SELECT value FROM settings WHERE key='zygisk'\"",
            )
            desired = p["zygisk"] == "on"
            if ("value=1" in current) != desired:
                android.modules(
                    e, i, prefix, "zygisk", dict(enable=desired, confirm=True)
                )
                errors.append("Zygisk modifié, redémarrage nécessaire.")
        except Exception as exc:
            errors.append(str(exc))
    if p.get("adbMode") in ("root", "unroot"):
        try:
            errors.append(adb_run(connect(e), p["adbMode"]).decode().strip())
        except Exception as exc:
            errors.append(str(exc))
    return list(filter(None, errors))


def play(e, meta, macro, start=0, single=False):
    i = meta["id"]
    require(macro["steps"], "Ajoutez une étape")
    cancel = threading.Event()
    with LOCK:
        require(i not in JOBS, "Lecture en cours")
        JOBS[i] = cancel
    try:
        check = session_guard(e, i)
        check()
        prefix = connect(e)
        from .automation import sequence

        number(start, 0, len(macro["steps"]) - 1)
        return sequence(e, i, prefix, macro, cancel, check, command, start, single)
    finally:
        with LOCK:
            JOBS.pop(i, None)


def handle(e, i, op, body, upload=None):
    e._validate_id(i)
    if op == "cancel":
        with LOCK:
            if i in JOBS:
                JOBS[i].set()
        return {}
    with e._exclusive("studio"):
        meta = e._load_meta(i)
        p = meta.get("studio", {})
        folder = queue_path(e, i)
        if op == "save":
            meta["studio"] = validate(body, meta)
            e._save_meta(meta)
        elif op == "queue":
            name = Path(body["name"]).name
            require(
                name.lower().endswith(".apk") and len(name.encode()) < 220,
                "Fichier .apk attendu",
            )
            try:
                with zipfile.ZipFile(upload) as archive:
                    require(
                        "AndroidManifest.xml" in archive.namelist(),
                        "Manifeste Android absent",
                    )
            except zipfile.BadZipFile:
                require(False, "APK illisible")
            target = folder / (name[:-4] + ".apk")
            require(not target.exists(), "Ce fichier est déjà en attente")
            upload.replace(target)
        elif op == "discard":
            name = body.get("name", "")
            require(
                name == Path(name).name and name.endswith((".apk", ".apks")),
                "Fichier invalide",
            )
            (folder / name).unlink(missing_ok=True)
        elif op != "read":
            e._ensure_running(meta)
            session_guard(e, i)()
            validate(p, meta)
            if op == "apply":
                return {"errors": after_start(e, meta)}
            if op == "diagnostic":
                prefix = connect(e)
                results = {}
                for prop in (
                    "ro.build.version.release",
                    "ro.build.version.sdk",
                    "ro.product.model",
                    "ro.product.brand",
                    "ro.product.device",
                    "ro.product.board",
                    "ro.soc.model",
                    "ro.soc.manufacturer",
                    "ro.product.cpu.abilist",
                    "ro.debuggable",
                ):
                    results[prop] = (
                        adb_run(prefix, "shell", "getprop", prop)
                        .decode(errors="replace")
                        .strip()
                    )
                results["ADB"] = adb_run(prefix, "shell", "id", "-u").decode().strip()
                for binary in ("su", "magisk"):
                    try:
                        results[binary] = (
                            adb_run(prefix, "shell", "command", "-v", binary)
                            .decode(errors="replace")
                            .strip()
                            or "Non visible"
                        )
                    except Exception:
                        results[binary] = "Non visible"
                return {"values": results}
            if op == "capture":
                data = adb_run(connect(e), "exec-out", "screencap", "-p")
                require(data.startswith(b"\x89PNG"), "Capture impossible")
                return {"png": base64.b64encode(data).decode()}
            if op == "play":
                index = body.get("index")
                number(index, 0, len(p.get("macros", [])) - 1)
                return play(
                    e,
                    meta,
                    p["macros"][index],
                    body.get("start", 0),
                    body.get("single") is True,
                )
            require(False, "Action inconnue")
        return {
            "profile": meta.get("studio", {}),
            "pending": sorted(x.name for x in folder.glob("*.apk*")),
        }
