"""Private, idle-expiring pkexec worker. Only fixed Waydroid controls."""

import contextlib
import io
import json
import os
import pwd
import re
import shutil
from pathlib import Path
import runpy
import select
import sys

IDLE = 1800


def reply(**data):
    print(json.dumps(data), flush=True)


def read_line(timeout):
    if not select.select([sys.stdin], [], [], timeout)[0]:
        return None
    line = sys.stdin.buffer.readline(65537)
    if not line or len(line) > 65536 or not line.endswith(b"\n"):
        return None
    return json.loads(line)


def remove_instance(profile):
    instance_id = profile.get("instance")
    if not isinstance(instance_id, str) or not re.fullmatch(
        r"[a-f0-9]{8}", instance_id
    ):
        raise ValueError("Session invalide.")
    uid = int(os.environ.get("PKEXEC_UID", "-1"))
    if uid < 1:
        raise ValueError("Utilisateur appelant introuvable.")
    home = Path(pwd.getpwuid(uid).pw_dir).resolve()
    root = Path(
        profile.get("instances_root", home / ".local/share/polydroid/instances")
    )
    target = root / instance_id
    if (
        not root.is_absolute()
        or home not in root.resolve().parents
        or root.name != "instances"
    ):
        raise ValueError("Racine PolyDroid invalide.")
    if root.is_symlink() or target.is_symlink() or target.resolve() != target:
        raise ValueError("Dossier de session redirigé.")
    if not target.is_dir() or target.parent.resolve() != root.resolve():
        raise ValueError("Dossier de session introuvable.")
    for folder in (
        target,
        target / "xdg",
        target / "xdg/waydroid",
        target / "xdg/waydroid/data",
    ):
        if folder.is_symlink() or folder.is_mount():
            raise ValueError("Dossier de session monté ou redirigé.")
    shutil.rmtree(target)


def serve(boot, limits, remove=remove_instance):
    reply(ready=True)
    while True:
        request = read_line(IDLE)
        if request is None:
            return
        try:
            op = request["operation"]
            profile = request["profile"]
            if op == "boot":
                with boot(profile):
                    reply(mounted=True)
                    if read_line(100) != {"release": True}:
                        return
                reply(done=True)
            elif op == "delete":
                remove(profile)
                reply(deleted=True)
            elif op == "limits":
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    limits(profile)
                reply(text=output.getvalue())
            else:
                raise ValueError("Action non autorisée.")
        except Exception as exc:
            reply(error=str(exc)[-400:] or "Opération refusée.")
            return


if __name__ == "__main__":
    os.environ.clear()
    os.environ["PATH"] = "/usr/bin"
    base = Path(__file__).resolve().parent
    boot = runpy.run_path(str(base / "boot_profile.py"))["mounted"]
    limits = runpy.run_path(str(base / "session_limits.py"))["main"]
    serve(boot, limits)
