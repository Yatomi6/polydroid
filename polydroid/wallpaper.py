"""Set a static home wallpaper before Android starts, never while running."""

import base64
import os
from pathlib import Path
from .util import atomic_write_bytes
from .studio import require

LIMIT = 8 * 1024 * 1024


def asset(e, i):
    return (e._inst_dir(i) if i else e.home) / "wallpaper.jpg"


def configure(e, i, action, content=b""):
    if i:
        e._load_meta(i)
    file = asset(e, i)
    if action == "put":
        require(
            content.startswith(b"\xff\xd8\xff")
            and content.endswith(b"\xff\xd9")
            and len(content) <= LIMIT,
            "Image JPEG invalide ou trop grande.",
        )
        atomic_write_bytes(file, content)
    elif action == "clear":
        file.unlink(missing_ok=True)
    else:
        require(action == "read", "Action inconnue.")
    return {
        "image": base64.b64encode(file.read_bytes()).decode() if file.is_file() else ""
    }


def apply(e, i, profile):
    mode = profile.get("wallpaper", "android")
    if mode == "android":
        return
    src = asset(e, i if mode == "session" else None)
    if not src.is_file():
        return
    require(
        os.getuid() == 1000,
        "Fond hors ligne disponible uniquement pour l’UID Android 1000.",
    )
    folder = e._data_dir(i)
    require(folder.resolve() == folder.absolute(), "Chemin de données redirigé.")
    for name in ("system", "users", "0"):
        folder = folder / name
        require(not folder.is_symlink(), "Dossier de fond non sûr.")
        folder.mkdir(mode=0o700 if name == "0" else 0o775, exist_ok=True)
        require(folder.stat().st_uid == os.getuid(), "Dossier Android non modifiable.")
    image = src.read_bytes()
    for name in ("wallpaper_orig", "wallpaper"):
        path = folder / name
        require(not path.is_symlink(), "Lien de fond non pris en charge.")
        if path.exists() and path.read_bytes() == image:
            continue
        if path.exists():
            backup = e._inst_dir(i) / ("previous-" + name)
            if not backup.exists():
                atomic_write_bytes(backup, path.read_bytes())
        atomic_write_bytes(path, image)
