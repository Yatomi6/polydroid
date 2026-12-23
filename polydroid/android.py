"""Fixed operations for the selected Android session. No shell text from HTTP."""

from pathlib import Path, PurePosixPath
import re, secrets, shlex, shutil, subprocess, tempfile, time, zipfile
from . import studio
from .studio import require, adb_run
from .util import ensure_private_dir

PKG = r"[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+"


def package(s):
    require(isinstance(s, str) and re.fullmatch(PKG, s), "Nom de paquet incorrect.")
    return s


def path(s):
    require(
        isinstance(s, str)
        and (s == "/sdcard" or s.startswith("/sdcard/"))
        and ".." not in PurePosixPath(s).parts
        and not re.search(r"[\x00-\x1f]", s),
        "Utilisez le stockage partagé /sdcard.",
    )
    return str(PurePosixPath(s))


def shell(prefix, *args, timeout=22):
    return (
        adb_run(prefix, "shell", shlex.join(args), timeout=timeout)
        .decode(errors="replace")
        .strip()
    )


def root(prefix, command, timeout=30):
    return shell(prefix, "su", "-c", command, timeout=timeout)


def read_modules(prefix):
    lines = root(
        prefix,
        """for d in /data/adb/modules/*; do
[ -f "$d/module.prop" ] || continue
echo "@@module"; echo "folder=${d##*/}"; cat "$d/module.prop"; echo
[ ! -e "$d/disable" ] || echo "disabled=1"
[ ! -e "$d/remove" ] || echo "removed=1"
[ ! -e "$d/zygisk" ] || echo "zygisk=1"
done; true""",
    )
    modules = []
    for block in lines.split("@@module")[1:]:
        data = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        if re.fullmatch("[A-Za-z0-9][A-Za-z0-9._-]{0,100}", data.get("folder", "")):
            modules.append(data)
    return modules


def choose_file(title, pattern="*", directory=False):
    cmd = ["zenity", "--file-selection", "--title=" + title]
    if directory:
        cmd.append("--directory")
    else:
        cmd.append("--file-filter=" + pattern)
    r = subprocess.run(cmd, capture_output=True, text=True)
    require(not r.returncode and r.stdout.strip(), "Sélection annulée.")
    return Path(r.stdout.rstrip("\n")).resolve(strict=True)


def stage_module(e, i):
    file = choose_file("Sélectionnez un module Magisk de confiance", "*.zip")
    require(
        file.is_file() and file.stat().st_size <= 512 * 1024**2, "Module trop grand."
    )
    tmp = ensure_private_dir(e._inst_dir(i) / "modules") / (
        secrets.token_hex(16) + ".zip"
    )
    shutil.copyfile(file, tmp)
    try:
        with zipfile.ZipFile(tmp) as z:
            require(
                "module.prop" in z.namelist()
                and z.getinfo("module.prop").file_size <= 65536,
                "module.prop absent ou illisible.",
            )
            props = z.read("module.prop").decode(errors="replace")
            require(
                re.search(r"(?m)^id=[A-Za-z][A-Za-z0-9._-]*\s*$", props),
                "Identifiant de module invalide.",
            )
            from .store import digest

            return dict(
                token=tmp.stem,
                manifest=props[:1600],
                digest=digest(tmp),
                scripts=[x for x in z.namelist() if x.endswith(".sh")][:20],
            )
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def modules(e, i, p, op, b):
    if op == "modules":
        data = read_modules(p)
        return {
            "modules": data,
            "magisk": root(p, "magisk -v"),
            "zygisk": root(
                p, "magisk --sqlite \"SELECT value FROM settings WHERE key='zygisk'\""
            ),
        }
    require(b.get("confirm") is True, "Confirmation requise.")
    if op == "zygisk":
        v = "1" if b.get("enable") is True else "0"
        return {
            "text": root(
                p,
                f"""magisk --sqlite "INSERT OR REPLACE INTO settings (key,value) VALUES ('zygisk',{v})" """,
            )
            or "Changement demandé. Redémarrez Android."
        }
    if op == "module-install":
        from .store import digest

        require(re.fullmatch("[a-f0-9]{32}", b["token"]), "Sélection expirée.")
        tmp = e._inst_dir(i) / "modules" / (b["token"] + ".zip")
        require(
            tmp.is_file() and not tmp.is_symlink() and digest(tmp) == b["digest"],
            "Archive modifiée.",
        )
        dest = "/data/local/tmp/pd-" + b["token"] + ".zip"
        adb_run(p, "push", str(tmp), dest, timeout=180)
        try:
            require(
                shell(p, "sha256sum", dest).split()[0] == b["digest"],
                "Copie non conforme.",
            )
            return {
                "text": root(p, "magisk --install-module " + dest, timeout=300)[-4000:]
            }
        finally:
            tmp.unlink(missing_ok=True)
            shell(p, "rm", dest)
    name = b["folder"]
    require(any(m["folder"] == name for m in read_modules(p)), "Module inconnu.")
    action = {
        "enable": "rm -f disable",
        "disable": "touch disable",
        "remove": "touch remove",
        "undo": "rm -f remove",
    }.get(b["action"])
    require(action, "Action non disponible.")
    root(p, "cd /data/adb/modules/" + name + " && " + action)
    return {"text": "Changement enregistré. Redémarrez la session."}


def install_splits(e, i, p):
    errors = []
    for archive in studio.queue_path(e, i).glob("*.apks"):
        try:
            with tempfile.TemporaryDirectory() as d, zipfile.ZipFile(archive) as z:
                files = []
                require(
                    sum(x.file_size for x in z.infolist()) < 6 * 1024**3,
                    "Archive volumineuse",
                )
                for k, member in enumerate(z.infolist()):
                    require(member.filename.endswith(".apk"), "Extension invalide")
                    f = Path(d) / f"{k}.apk"
                    with z.open(member) as src, f.open("wb") as out:
                        shutil.copyfileobj(src, out)
                    files.append(str(f))
                require(
                    b"Success"
                    in adb_run(p, "install-multiple", "-r", *files, timeout=360),
                    "Installation refusée.",
                )
                archive.unlink()
        except Exception as exc:
            errors.append(str(exc))
    return errors


def settings(prefix, opts):
    if not opts:
        return
    if "proxy" in opts:
        proxy = opts["proxy"]
        require(
            not proxy
            or re.fullmatch(r"[A-Za-z0-9.-]+:\d{1,5}", proxy)
            and 0 < int(proxy.split(":")[-1]) <= 65535,
            "Proxy attendu sous la forme hôte:port.",
        )
        shell(prefix, "settings", "put", "global", "http_proxy", proxy or ":0")
    if "dns" in opts:
        dns = opts["dns"]
        require(
            not dns or re.fullmatch("[A-Za-z0-9.-]{1,253}", dns), "Hôte DNS invalide."
        )
        if dns:
            shell(prefix, "settings", "put", "global", "private_dns_specifier", dns)
        shell(
            prefix,
            "settings",
            "put",
            "global",
            "private_dns_mode",
            "hostname" if dns else "opportunistic",
        )
    if "animations" in opts:
        value = str(opts["animations"])
        require(value in ("0", "0.5", "1", "1.0"), "Échelle invalide.")
        for key in (
            "window_animation_scale",
            "transition_animation_scale",
            "animator_duration_scale",
        ):
            shell(prefix, "settings", "put", "global", key, value)
    if opts.get("rotation") in ["auto", "0", "1", "2", "3"]:
        v = opts["rotation"]
        shell(
            prefix,
            "settings",
            "put",
            "system",
            "accelerometer_rotation",
            "1" if v == "auto" else "0",
        )
        if v != "auto":
            shell(prefix, "settings", "put", "system", "user_rotation", v)


def inspect_files(p, folder):
    directory = path(folder)
    script = (
        "cd "
        + shlex.quote(directory)
        + ' && for f in *; do [ -e "$f" ] || continue; if [ -d "$f" ]; then echo "D$f"; else echo "F$f"; fi; done'
    )
    data = adb_run(p, "shell", script).decode(errors="replace")
    return {
        "directory": directory,
        "entries": [
            {"name": x[1:], "dir": x[0] == "D"}
            for x in data.splitlines()
            if x and x[0] in "DF"
        ][:2000],
    }


def transfer(p, op, b):
    location = path(b.get("path", "/sdcard"))
    if op == "files":
        return inspect_files(p, location)
    if op == "relocate":
        require(
            location != "/sdcard" and not location.startswith("/sdcard/Android/"),
            "Choisissez un document personnel.",
        )
        mode = b.get("mode")
        require(mode in ("move", "copy", "trash"), "Opération inconnue.")
        if mode == "trash":
            require(
                not location.startswith("/sdcard/Corbeille-PolyDroid"),
                "Élément déjà dans la corbeille.",
            )
            shell(p, "mkdir", "-p", "/sdcard/Corbeille-PolyDroid")
            target = (
                "/sdcard/Corbeille-PolyDroid/"
                + str(time.time_ns())
                + "-"
                + PurePosixPath(location).name
            )
        else:
            target = path(b["target"])
        require(
            target != "/sdcard"
            and not target.startswith("/sdcard/Android/")
            and target != location
            and not target.startswith(location + "/"),
            "Destination invalide.",
        )
        shell(p, "test", "!", "-e", target)
        shell(p, "test", "!", "-L", location)
        if mode == "copy":
            shell(p, "cp", "-Rn", location, target, timeout=600)
        else:
            shell(p, "mv", "-n", location, target, timeout=600)
        return {"path": target}
    if op == "folder":
        name = b["name"]
        require(name and "/" not in name, "Nom invalide.")
        shell(p, "mkdir", path(location + "/" + name))
        return {}
    if op == "send":
        item = choose_file("Envoyer dans Android", directory=bool(b.get("directory")))
        require(not item.is_symlink(), "Lien non pris en charge.")
        if item.is_dir():
            require(
                not any(f.is_symlink() for f in item.rglob("*")),
                "Dossier contenant des liens.",
            )
        dest = path(location + "/" + item.name)
        require(
            shell(
                p,
                "sh",
                "-c",
                "if [ -e " + shlex.quote(dest) + " ]; then echo exists; fi",
            )
            != "exists",
            "Un fichier du même nom existe déjà.",
        )
        return {
            "text": adb_run(p, "push", str(item), dest, timeout=900).decode(
                errors="replace"
            )
        }
    if op == "receive":
        folder = choose_file("Destination sur le PC", directory=True)
        dest = folder / PurePosixPath(location).name
        require(
            not dest.exists() and not dest.is_symlink(), "Destination déjà utilisée."
        )
        return {
            "text": adb_run(p, "pull", location, str(dest), timeout=900).decode(
                errors="replace"
            )
        }
    if op == "copy-png":
        require(location.lower().endswith(".png"), "Choisissez un PNG.")
        data = adb_run(p, "exec-out", "cat " + shlex.quote(location))
        require(
            data.startswith(b"\x89PNG") and len(data) < 30 * 1024**2,
            "Image PNG invalide ou trop grande.",
        )
        subprocess.run(
            ["wl-copy", "--type", "image/png"], input=data, check=True, timeout=5
        )
        return {"text": "Image dans le presse-papiers Linux."}
    if op == "paste-png":
        data = subprocess.check_output(
            ["wl-paste", "--type", "image/png", "--no-newline"], timeout=5
        )
        require(
            data.startswith(b"\x89PNG") and len(data) < 30 * 1024**2,
            "Aucun PNG valide dans le presse-papiers Linux.",
        )
        with tempfile.NamedTemporaryFile() as f:
            f.write(data)
            f.flush()
            adb_run(
                p,
                "push",
                f.name,
                location + "/Clipboard-" + str(time.time_ns()) + ".png",
            )
        return {"text": "PNG copié dans le dossier Android."}


REPORTS = {
    "system": ["getprop", "ro.build.fingerprint"],
    "version": ["getprop", "ro.build.version.release"],
    "memory": ["dumpsys", "meminfo", "-s"],
    "activity": ["dumpsys", "activity", "activities"],
    "cpu": ["dumpsys", "cpuinfo"],
    "storage": ["df", "-h", "/data"],
    "network": ["ip", "addr", "show", "eth0"],
    "traffic": ["cat", "/proc/net/dev"],
    "routes": ["ip", "route"],
    "connectivity": ["dumpsys", "connectivity"],
    "logcat": ["logcat", "-d", "-t", "250", "-v", "time"],
    "crashes": ["logcat", "-d", "-b", "crash", "-t", "80"],
    "apps": ["pm", "list", "packages", "-3"],
    "components": ["pm", "list", "packages", "-s"],
    "disabled": ["pm", "list", "packages", "-d"],
    "display": ["wm", "size"],
    "density": ["wm", "density"],
    "input": ["dumpsys", "input"],
    "identity": ["id"],
    "power": ["dumpsys", "power"],
    "battery": ["dumpsys", "battery"],
    "abi": ["getprop", "ro.product.cpu.abilist"],
    "sdk": ["getprop", "ro.build.version.sdk"],
}
SCREENS = {
    "google": "android.settings.ADD_ACCOUNT_SETTINGS",
    "accounts": "android.settings.SYNC_SETTINGS",
    "vpn": "android.settings.VPN_SETTINGS",
    "network": "android.settings.WIRELESS_SETTINGS",
    "apps": "android.settings.APPLICATION_SETTINGS",
    "permissions": "android.settings.MANAGE_APPLICATIONS_SETTINGS",
    "development": "android.settings.APPLICATION_DEVELOPMENT_SETTINGS",
    "accessibility": "android.settings.ACCESSIBILITY_SETTINGS",
    "display": "android.settings.DISPLAY_SETTINGS",
}


def execute(e, i, op, b):
    with e._exclusive("Android"):
        meta = e.ensure_apps_running(i)
        check = studio.session_guard(e, i)
        check()
        if op == "stage":
            return stage_module(e, i)
        if op == "host-console":
            require(b.get("confirm") is True, "Confirmation requise.")
            subprocess.Popen(
                ["xdg-terminal-exec", "sudo", "waydroid", "shell"],
                start_new_session=True,
            )
            return {}
        p = studio.connect(e)
        if op in ("modules", "module-install", "module-change", "zygisk"):
            return modules(e, i, p, op, b)
        if op in (
            "files",
            "relocate",
            "folder",
            "send",
            "receive",
            "copy-png",
            "paste-png",
        ):
            return transfer(p, op, b)
        if op == "listing":
            store_id = {
                "aurora": "com.aurora.store",
                "play": "com.android.vending",
            }.get(b.get("shop"))
            require(store_id, "Boutique inconnue.")
            pkg = package(b.get("package"))
            require(
                shell(p, "pm", "path", store_id).startswith("package:"),
                "Boutique absente de cette session.",
            )
            result = shell(
                p,
                "am",
                "start",
                "-a",
                "android.intent.action.VIEW",
                "-d",
                "market://details?id=" + pkg,
                "-p",
                store_id,
            )
            require(
                "Error" not in result,
                "Impossible d’ouvrir cette fiche dans la boutique.",
            )
            return {"text": result}
        if op == "screen":
            require(b["name"] in SCREENS, "Écran inconnu.")
            return {"text": shell(p, "am", "start", "-a", SCREENS[b["name"]])}
        if op == "report":
            kind = b.get("name")
            if kind == "package":
                out = shell(p, "dumpsys", "package", package(b.get("package")))
            elif kind == "dns":
                host = b.get("host", "")
                require(
                    re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9.-]{0,251}", host),
                    "Hôte invalide.",
                )
                out = shell(p, "ping", "-c", "2", "-W", "3", host)
            elif kind == "tree":
                out = adb_run(p, "exec-out", "uiautomator dump /dev/tty").decode(
                    errors="replace"
                )
            else:
                require(kind in REPORTS, "Rapport inconnu.")
                out = shell(p, *REPORTS[kind])
            return {"text": out[:80000]}
        if op == "adb-level":
            require(b.get("level") in ("root", "unroot"), "Choix ADB invalide.")
            return {"text": adb_run(p, b["level"]).decode(errors="replace")}
        if op == "shizuku":
            return {
                "text": shell(
                    p, "sh", "/sdcard/Android/data/moe.shizuku.privileged.api/start.sh"
                )
            }
        if op == "component":
            pkg = package(b["package"])
            require(pkg in studio.PACKAGES, "Ce paquet système est protégé.")
            return {
                "text": shell(
                    p,
                    "pm",
                    "enable" if b.get("enabled") else "disable-user",
                    "--user",
                    "0",
                    pkg,
                )
            }
        if op == "versions":
            out = shell(p, "pm", "list", "packages", "--show-versioncode")
            return {
                "versions": {
                    k: int(v)
                    for k, v in re.findall(r"package:([\w.]+)\s+versionCode:(\d+)", out)
                },
                "sdk": shell(p, "getprop", "ro.build.version.sdk"),
                "abi": shell(p, "getprop", "ro.product.cpu.abilist"),
            }
        if op == "user-apps":
            return {
                "items": shell(p, "pm", "list", "packages", "-3")
                .replace("package:", "")
                .splitlines()
            }
        if op == "settings":
            settings(p, meta.get("studio", {}).get("android"))
            return {}
        if op == "bridge":
            port = studio.number(b["port"], 1024, 65535)
            require(b["action"] in ("add", "remove"), "Action inconnue.")
            args = (
                ["forward", "--remove", "tcp:" + port]
                if b["action"] == "remove"
                else [
                    "forward",
                    "--no-rebind",
                    "tcp:" + port,
                    "tcp:" + studio.number(b["guest"], 1, 65535),
                ]
            )
            return {"text": adb_run(p, *args).decode()}
        require(False, "Action Android inconnue.")
