"""Moteur PolyDroid : instances, sessions Waydroid, sauvegardes et identités."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Iterator

from . import studio, wallpaper, fleet
from . import APP_NAME, __version__
from .helper_client import HelperClient, HelperError, HelperUnavailable
from .identity import (
    COLORS,
    generate_identity,
    identity_for_display,
    inspect_identity,
    rotate_data_identity,
    validate_identity,
    _new_gsf_id,
)
from .omarchy import OmarchyDND
from .runtime import WaydroidRuntime
from .util import (
    atomic_write_json,
    ensure_private_dir,
    human_bytes,
    now_local_compact,
    read_json,
    read_os_release,
    tail_text,
    try_flock,
    utcnow_iso,
)

ID_RE = re.compile(r"^[0-9a-f]{8}$")
BACKUP_RE = re.compile(
    r"^([0-9a-f]{8})__(\d{8}-\d{6})(?:__([a-z0-9-]{1,32}))?\.tar\.gz$"
)
PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+$")
MAX_INSTANCES = 32
MAX_BACKUP_NOTE = 160
MAX_BACKUP_BYTES = 2 * 1024 * 1024 * 1024  # 2 Gio

DEFAULT_SETTINGS = {"auto_rotate": False, "auto_open_ui": True}
DEFAULT_STATE = {
    "version": 1,
    "settings": {"dnd_on_start": True},
    "active": None,
    "activity": [],
}


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra


def default_home() -> Path:
    explicit = os.environ.get("POLYDROID_HOME")
    if explicit:
        return Path(explicit).expanduser()
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base).expanduser() / "polydroid"


def _clean_text(value: Any, field: str, max_len: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ApiError(400, "invalid_value", f"Le champ « {field} » est invalide.")
    cleaned = " ".join(value.split())
    if not cleaned and not allow_empty:
        raise ApiError(
            400, "invalid_value", f"Le champ « {field} » ne peut pas être vide."
        )
    if len(cleaned) > max_len:
        raise ApiError(
            400, "invalid_value", f"Le champ « {field} » dépasse {max_len} caractères."
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ApiError(
            400,
            "invalid_value",
            f"Le champ « {field} » contient des caractères interdits.",
        )
    return cleaned


def _clean_notes(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, "invalid_value", "Les notes sont invalides.")
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    cleaned = "".join(ch for ch in cleaned if ch == "\n" or ord(ch) >= 32)
    if len(cleaned) > 280:
        raise ApiError(400, "invalid_value", "Les notes dépassent 280 caractères.")
    return cleaned


def _bool_param(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ApiError(
            400, "invalid_value", f"Le paramètre « {field} » doit être un booléen."
        )
    return value


class Engine:
    def __init__(
        self,
        home: str | Path | None = None,
        runtime: WaydroidRuntime | None = None,
        dnd: OmarchyDND | None = None,
        helper: HelperClient | None = None,
        start_timeout: float | None = None,
    ):
        self.home = ensure_private_dir(Path(home) if home else default_home())
        self.instances_dir = ensure_private_dir(self.home / "instances")
        self.backups_dir = ensure_private_dir(self.home / "backups")
        self.state_path = self.home / "state.json"
        self.state = self._load_state()
        self.runtime = runtime or WaydroidRuntime(start_timeout=start_timeout)
        self.dnd = dnd or OmarchyDND()
        self.helper = helper or HelperClient()
        if start_timeout is not None:
            self.runtime.start_timeout = float(start_timeout)
        self._op_lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._finalize_lock = threading.Lock()
        self._procs: dict[str, subprocess.Popen[Any]] = {}
        self._transition: dict[str, Any] | None = None
        self._live_cache: dict[str, tuple[Path, float, dict[str, Any]]] = {}
        self._size_cache: dict[str, tuple[float, int]] = {}
        self._runtime_cache: tuple[float, dict[str, Any]] | None = None
        self._reaper_threads: list[threading.Thread] = []

    # ------------------------------------------------------------------ état
    def _load_state(self) -> dict[str, Any]:
        data = read_json(self.state_path, None)
        state = copy.deepcopy(DEFAULT_STATE)
        if isinstance(data, dict):
            state.update(
                {
                    key: value
                    for key, value in data.items()
                    if key in ("version", "settings", "active", "activity")
                }
            )
        if not isinstance(state.get("settings"), dict):
            state["settings"] = {"dnd_on_start": True}
        state["settings"].setdefault("dnd_on_start", True)
        state["settings"]["dnd_on_start"] = bool(state["settings"]["dnd_on_start"])
        if not isinstance(state.get("activity"), list):
            state["activity"] = []
        if not isinstance(state.get("active"), dict):
            state["active"] = None
        if not isinstance(state.get("version"), int):
            state["version"] = 1
        return state

    def _save_state_locked(self) -> None:
        atomic_write_json(self.state_path, self.state, mode=0o600)

    @contextlib.contextmanager
    def _exclusive(self, _label: str = "opération") -> Iterator[None]:
        if not self._op_lock.acquire(blocking=False):
            raise ApiError(
                409,
                "busy",
                "Une autre opération est déjà en cours. Patientez quelques secondes.",
            )
        fd: int | None = None
        try:
            fd = os.open(self.home / ".operation.lock", os.O_RDWR | os.O_CREAT, 0o600)
            with try_flock(fd, True) as got:
                if not got:
                    raise ApiError(
                        409,
                        "busy",
                        "Une autre fenêtre PolyDroid agit déjà sur les instances.",
                    )
                yield
        finally:
            if fd is not None:
                with contextlib.suppress(OSError):
                    os.close(fd)
            self._op_lock.release()

    def _set_transition(self, instance_id: str | None, status: str, name: str) -> None:
        with self._state_lock:
            self._transition = {
                "instance_id": instance_id,
                "status": status,
                "name": name,
            }

    def _clear_transition(self) -> None:
        with self._state_lock:
            self._transition = None

    def _append_activity_locked(
        self,
        message: str,
        kind: str = "info",
        level: str = "info",
        meta: dict[str, Any] | None = None,
        instance_id: str | None = None,
        instance_name: str | None = None,
        color: str | None = None,
    ) -> dict[str, Any]:
        entry = {
            "ts": utcnow_iso(),
            "type": kind,
            "level": level,
            "message": message,
            "instance_id": instance_id or (meta or {}).get("id"),
            "instance_name": instance_name or (meta or {}).get("name"),
            "color": color or (meta or {}).get("color"),
        }
        activity = self.state.setdefault("activity", [])
        activity.insert(0, entry)
        del activity[100:]
        return entry

    def _log_locked(
        self,
        message: str,
        kind: str = "info",
        level: str = "info",
        meta: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        with self._state_lock:
            self._append_activity_locked(message, kind, level, meta=meta, **kwargs)
            self._save_state_locked()

    # -------------------------------------------------------------- chemins
    @staticmethod
    def _validate_id(instance_id: str) -> str:
        if not isinstance(instance_id, str) or not ID_RE.fullmatch(instance_id):
            raise ApiError(404, "instance_not_found", "Instance introuvable.")
        return instance_id

    def _inst_dir(self, instance_id: str) -> Path:
        self._validate_id(instance_id)
        return self.instances_dir / instance_id

    def _meta_path(self, instance_id: str) -> Path:
        return self._inst_dir(instance_id) / "instance.json"

    def _xdg_dir(self, instance_id: str) -> Path:
        return self._inst_dir(instance_id) / "xdg"

    def _data_dir(self, instance_id: str) -> Path:
        return self._xdg_dir(instance_id) / "waydroid" / "data"

    def _log_path(self, instance_id: str) -> Path:
        return self._inst_dir(instance_id) / "logs" / "session.log"

    def _apps_cache_path(self, instance_id: str) -> Path:
        return self._inst_dir(instance_id) / "apps_cache.json"

    def _tmp_dir(self, instance_id: str) -> Path:
        return self._inst_dir(instance_id) / "tmp"

    @staticmethod
    def _normalize_meta(meta: dict[str, Any]) -> dict[str, Any]:
        meta.setdefault("notes", "")
        meta.setdefault("created_at", utcnow_iso())
        meta.setdefault("updated_at", meta.get("created_at"))
        meta.setdefault("last_started_at", None)
        meta.setdefault("last_stopped_at", None)
        meta.setdefault("last_error", None)
        meta.setdefault("identity_revision", 1)
        meta.setdefault("rotation_count", 0)
        meta.setdefault("identity_rotated_at", meta.get("created_at"))
        if meta.get("color") not in COLORS:
            meta["color"] = COLORS[0]
        if not isinstance(meta.get("settings"), dict):
            meta["settings"] = {}
        for key, value in DEFAULT_SETTINGS.items():
            meta["settings"].setdefault(key, value)
            meta["settings"][key] = bool(meta["settings"][key])
        return meta

    def _load_meta(self, instance_id: str) -> dict[str, Any]:
        self._validate_id(instance_id)
        path = self._meta_path(instance_id)
        if path.is_symlink():
            raise ApiError(404, "instance_not_found", "Instance introuvable.")
        data = read_json(path, None)
        if not isinstance(data, dict) or data.get("id") != instance_id:
            raise ApiError(404, "instance_not_found", "Instance introuvable.")
        return self._normalize_meta(data)

    def _save_meta(self, meta: dict[str, Any]) -> None:
        meta["updated_at"] = utcnow_iso()
        atomic_write_json(self._meta_path(meta["id"]), meta, mode=0o600)

    def _safe_reload_meta(
        self, instance_id: str, fallback: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            return self._load_meta(instance_id)
        except ApiError:
            return fallback

    def _load_all_meta(self) -> list[dict[str, Any]]:
        metas: list[dict[str, Any]] = []
        try:
            entries = list(self.instances_dir.iterdir())
        except OSError:
            return metas
        for entry in entries:
            if (
                not entry.is_dir()
                or entry.is_symlink()
                or not ID_RE.fullmatch(entry.name)
            ):
                continue
            if not (entry / "instance.json").is_file():
                continue
            try:
                metas.append(self._load_meta(entry.name))
            except ApiError:
                continue
        metas.sort(
            key=lambda item: (item.get("created_at") or "", item.get("name") or "")
        )
        return metas

    def _all_macs(self, exclude_id: str | None = None) -> set[str]:
        macs: set[str] = set()
        for meta in self._load_all_meta():
            if meta["id"] == exclude_id:
                continue
            identity = meta.get("identity") or {}
            for key in ("veth_mac", "wifi_mac", "bt_mac"):
                if identity.get(key):
                    macs.add(str(identity[key]).lower())
        return macs

    def _invalidate_instance(self, instance_id: str) -> None:
        self._live_cache.pop(instance_id, None)
        self._size_cache.pop(instance_id, None)

    def _invalidate_live(self, instance_id: str) -> None:
        self._live_cache.pop(instance_id, None)

    def _invalidate_size(self, instance_id: str) -> None:
        self._size_cache.pop(instance_id, None)

    # ------------------------------------------------------------- sondages
    def _probe_runtime_base(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._runtime_cache and now - self._runtime_cache[0] < 20.0:
            return copy.deepcopy(self._runtime_cache[1])
        binary = self.runtime.binary
        version = self.runtime.version() if binary else None
        available = bool(binary and version)
        initialized = self.runtime.initialized() if available else False
        lxc_version: str | None = None
        lxc_bin = (
            os.environ.get("POLYDROID_LXC_INFO_BIN")
            or shutil.which("lxc-info")
            or "/usr/bin/lxc-info"
        )
        if os.path.exists(lxc_bin):
            try:
                proc = subprocess.run(
                    [lxc_bin, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=4,
                    check=False,
                )
                match = re.search(
                    r"(\d+\.\d+(?:\.\d+)?)", (proc.stdout or "") + (proc.stderr or "")
                )
                if match:
                    lxc_version = match.group(1)
            except (OSError, subprocess.SubprocessError):
                pass
        osr = read_os_release()
        workdir = self.runtime.workdir
        image_bytes = 0
        for name in ("system.img", "vendor.img"):
            with contextlib.suppress(OSError):
                image_bytes += (workdir / "images" / name).stat().st_size
        base = {
            "waydroid": {
                "available": available,
                "version": version,
                "initialized": initialized,
                "bin": binary,
                "workdir": str(workdir),
                "mode": "exclusive",
                "mode_label": "Exclusif · 1 session",
                "image_label": self.runtime.image_label(),
                "error": None if available else "Waydroid est introuvable",
            },
            "lxc": {"version": lxc_version},
            "os": {
                "name": osr.get("NAME", "Linux"),
                "version": osr.get("VERSION_ID", ""),
                "pretty": osr.get("PRETTY_NAME", osr.get("NAME", "Linux")),
            },
            "template": {
                "android_label": self.runtime.image_label(),
                "image_bytes": image_bytes,
            },
        }
        self._runtime_cache = (now, copy.deepcopy(base))
        return base

    def _probe_runtime(self) -> dict[str, Any]:
        base = self._probe_runtime_base()
        omarchy = self.dnd.status()
        with self._state_lock:
            settings = copy.deepcopy(self.state.get("settings", {}))
            active = copy.deepcopy(self.state.get("active"))
        omarchy["auto_silence"] = bool(settings.get("dnd_on_start", True))
        omarchy["changed_by_session"] = bool(active and active.get("dnd_changed"))
        omarchy["previous"] = active.get("dnd_previous") if active else None
        helper = self.helper.status()
        if not helper.get("available"):
            sock = getattr(self.helper, "socket_path", None)
            if sock and not os.path.exists(sock):
                helper["reason"] = "Assistant privilégié non installé"
        base["omarchy"] = omarchy
        base["helper"] = helper
        return base

    # -------------------------------------------------------------- tailles
    def _dir_size(self, instance_id: str, path: Path) -> int:
        cached = self._size_cache.get(instance_id)
        if cached and time.monotonic() - cached[0] < 20.0:
            return cached[1]
        total = 0
        if path.is_dir():
            try:
                proc = subprocess.run(
                    ["du", "-sb", str(path)],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    total = int(proc.stdout.split()[0])
                else:
                    total = self._walk_size(path)
            except (OSError, ValueError, subprocess.SubprocessError):
                total = self._walk_size(path)
        self._size_cache[instance_id] = (time.monotonic(), total)
        return total

    @staticmethod
    def _walk_size(path: Path) -> int:
        total = 0
        for root, _dirs, files in os.walk(path):
            for name in files:
                try:
                    total += os.lstat(os.path.join(root, name)).st_size
                except OSError:
                    pass
        return total

    def _live_identity(self, instance_id: str, data_dir: Path) -> dict[str, Any]:
        cached = self._live_cache.get(instance_id)
        if cached and cached[0] == data_dir and time.monotonic() - cached[1] < 8.0:
            return copy.deepcopy(cached[2])
        data = inspect_identity(data_dir)
        self._live_cache[instance_id] = (data_dir, time.monotonic(), data)
        return copy.deepcopy(data)

    # ---------------------------------------------------------- sauvegardes
    def _backup_path(self, filename: str) -> Path:
        if not isinstance(filename, str) or not BACKUP_RE.fullmatch(filename):
            raise ApiError(400, "invalid_backup_name", "Nom de sauvegarde invalide.")
        path = self.backups_dir / filename
        if path.is_symlink() or not path.is_file():
            raise ApiError(404, "backup_not_found", "Sauvegarde introuvable.")
        return path

    @staticmethod
    def _sidecar_path(path: Path) -> Path:
        return path.with_name(path.name + ".sha256")

    @staticmethod
    def _read_backup_manifest(path: Path) -> dict[str, Any] | None:
        try:
            with tarfile.open(path, "r:gz") as tf:
                try:
                    member = tf.next()
                except (tarfile.TarError, EOFError, OSError):
                    return None
                if (
                    member is None
                    or member.name != "manifest.json"
                    or not member.isfile()
                    or member.size > 100_000
                ):
                    return None
                extracted = tf.extractfile(member)
                if extracted is None:
                    return None
                data = json.loads(extracted.read().decode("utf-8"))
                return data if isinstance(data, dict) else None
        except (tarfile.TarError, OSError, ValueError, EOFError):
            return None

    def _backup_summary(self, path: Path) -> dict[str, Any]:
        match = BACKUP_RE.fullmatch(path.name)
        instance_id = match.group(1) if match else ""
        manifest = self._read_backup_manifest(path) or {}
        stat = path.stat()
        instance_exists = (
            bool(instance_id)
            and (self.instances_dir / instance_id / "instance.json").is_file()
        )
        created_at = manifest.get("created_at")
        if not isinstance(created_at, str) or not created_at:
            created_at = datetime_from_timestamp(stat.st_mtime)
        size = stat.st_size
        return {
            "filename": path.name,
            "instance_id": manifest.get("instance_id") or instance_id,
            "instance_name": manifest.get("instance_name") or "Instance supprimée",
            "created_at": created_at,
            "kind": manifest.get("kind") or "manual",
            "notes": manifest.get("notes") or "",
            "size_bytes": size,
            "size_label": human_bytes(size),
            "identity_revision": manifest.get("identity_revision"),
            "valid": bool(manifest),
            "has_checksum": self._sidecar_path(path).is_file(),
            "instance_exists": instance_exists,
            "download_url": f"/api/backups/{path.name}/download",
        }

    def list_backups(self, instance_id: str | None = None) -> dict[str, Any]:
        if instance_id is not None:
            self._validate_id(instance_id)
        files: list[Path] = []
        try:
            for path in self.backups_dir.iterdir():
                if (
                    not path.is_file()
                    or path.is_symlink()
                    or not BACKUP_RE.fullmatch(path.name)
                ):
                    continue
                if instance_id is not None and not path.name.startswith(
                    instance_id + "__"
                ):
                    continue
                files.append(path)
        except OSError:
            files = []
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        items = [self._backup_summary(path) for path in files]
        total_bytes = sum(item["size_bytes"] for item in items)
        return {
            "backups": items,
            "count": len(items),
            "total_bytes": total_bytes,
            "total_label": human_bytes(total_bytes),
        }

    def _backup_usage(self) -> tuple[int, int]:
        count = 0
        total = 0
        try:
            for path in self.backups_dir.iterdir():
                if (
                    path.is_file()
                    and not path.is_symlink()
                    and BACKUP_RE.fullmatch(path.name)
                ):
                    count += 1
                    total += path.stat().st_size
        except OSError:
            pass
        return count, total

    def _backup_files_for(self, instance_id: str) -> list[Path]:
        try:
            return sorted(
                (
                    p
                    for p in self.backups_dir.iterdir()
                    if p.is_file()
                    and not p.is_symlink()
                    and p.name.startswith(instance_id + "__")
                    and BACKUP_RE.fullmatch(p.name)
                ),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return []

    @staticmethod
    def _extract_safely(tf: tarfile.TarFile, destination: Path) -> None:
        try:
            tf.extractall(destination, filter="data")
            return
        except TypeError:
            pass  # Python < 3.12 : repli avec validation manuelle
        except tarfile.TarError as exc:
            raise ApiError(
                400, "backup_invalid", f"Sauvegarde illisible ou dangereuse : {exc}"
            ) from exc
        base = destination.resolve()
        members = tf.getmembers()
        for member in members:
            name = member.name
            target = (destination / name).resolve()
            if Path(name).is_absolute() or os.path.commonpath(
                [str(base), str(target)]
            ) != str(base):
                raise ApiError(
                    400, "backup_invalid", "La sauvegarde contient un chemin interdit."
                )
            if member.isdev() or member.isfifo() or member.issym() or member.islnk():
                raise ApiError(
                    400,
                    "backup_invalid",
                    "La sauvegarde contient un lien ou périphérique interdit.",
                )
        try:
            tf.extractall(destination, members=members)
        except (tarfile.TarError, OSError) as exc:
            raise ApiError(
                400, "backup_invalid", f"Sauvegarde illisible : {exc}"
            ) from exc

    def _verify_checksum(self, path: Path) -> None:
        sidecar = self._sidecar_path(path)
        if not sidecar.is_file():
            return
        try:
            expected = sidecar.read_text(encoding="utf-8").strip().split()[0].lower()
        except (OSError, IndexError):
            return
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            return
        digest = hashlib.sha256()
        try:
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
        except OSError as exc:
            raise ApiError(
                500, "backup_read_failed", f"Lecture impossible : {exc}"
            ) from exc
        if digest.hexdigest() != expected:
            raise ApiError(
                400,
                "backup_corrupted",
                "La somme de contrôle de cette sauvegarde ne correspond pas. Elle est corrompue ou modifiée.",
            )

    def _create_backup_locked(
        self,
        meta: dict[str, Any],
        kind: str = "manual",
        suffix: str | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        instance_id = meta["id"]
        if self._is_locked(instance_id):
            raise ApiError(
                409,
                "instance_active",
                "Arrêtez l'instance avant de créer une sauvegarde.",
            )
        inst_dir = self._inst_dir(instance_id)
        xdg = self._xdg_dir(instance_id)
        if not xdg.is_dir():
            raise ApiError(
                500,
                "data_missing",
                "Le dossier de données de l'instance est introuvable.",
            )
        if suffix is None:
            suffix = {
                "manual": None,
                "auto": "auto",
                "pre-restore": "avant-restauration",
                "pre-delete": "avant-suppression",
            }.get(kind)
        if suffix is not None and not re.fullmatch(r"[a-z0-9-]{1,32}", suffix):
            suffix = "auto"
        stamp = now_local_compact()
        base_name = f"{instance_id}__{stamp}" + (f"__{suffix}" if suffix else "")
        filename = base_name + ".tar.gz"
        counter = 2
        while (self.backups_dir / filename).exists():
            filename = f"{base_name}-{counter}.tar.gz"
            counter += 1

        manifest = {
            "format": 1,
            "app": "polydroid",
            "kind": kind,
            "instance_id": instance_id,
            "instance_name": meta["name"],
            "created_at": utcnow_iso(),
            "identity_revision": meta.get("identity_revision", 1),
            "identity_rotated_at": meta.get("identity_rotated_at"),
            "identity": meta.get("identity"),
            "settings": meta.get("settings"),
            "studio": meta.get("studio", {}),
            "notes": notes or "",
        }
        payload = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        tmp = self.backups_dir / f".tmp-{secrets.token_hex(6)}.tar.gz"
        final = self.backups_dir / filename
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            with tarfile.open(tmp, "w:gz", compresslevel=6) as tf:
                info = tarfile.TarInfo("manifest.json")
                info.size = len(payload)
                info.mode = 0o600
                info.mtime = int(time.time())
                info.uid = os.getuid()
                info.gid = os.getgid()
                tf.addfile(info, io.BytesIO(payload))

                def _filter(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
                    if ti.isdev() or ti.isfifo():
                        return None
                    ti.uid = os.getuid()
                    ti.gid = os.getgid()
                    ti.uname = ""
                    ti.gname = ""
                    return ti

                tf.add(str(xdg), arcname="xdg", recursive=True, filter=_filter)
            digest = hashlib.sha256()
            with open(tmp, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
            os.chmod(tmp, 0o600)
            os.replace(tmp, final)
            atomic_write_text_mode(
                self._sidecar_path(final), f"{digest.hexdigest()}  {filename}\n", 0o600
            )
            self._invalidate_size(instance_id)
        except (OSError, tarfile.TarError, ValueError) as exc:
            with contextlib.suppress(OSError):
                tmp.unlink()
            with contextlib.suppress(OSError):
                final.unlink()
            with contextlib.suppress(OSError):
                self._sidecar_path(final).unlink()
            raise ApiError(
                500, "backup_failed", f"Impossible de créer la sauvegarde : {exc}"
            ) from exc
        return self._backup_summary(final)

    def create_backup(
        self, instance_id: str, note: str | None = None
    ) -> dict[str, Any]:
        if note is not None:
            note = (
                _clean_text(note, "note", MAX_BACKUP_NOTE, allow_empty=True)
                if note.strip()
                else ""
            )
        with self._exclusive("sauvegarde"):
            self._reconcile()
            meta = self._load_meta(instance_id)
            summary = self._create_backup_locked(
                meta, "manual", suffix=None, notes=note or ""
            )
            self._log_locked(
                f"Sauvegarde créée pour {meta['name']} ({summary['size_label']})",
                "backup",
                "success",
                meta=meta,
            )
            return summary

    def restore_backup(
        self, filename: str, safety_backup: bool = True
    ) -> dict[str, Any]:
        path = self._backup_path(filename)
        manifest = self._read_backup_manifest(path)
        if (
            not manifest
            or manifest.get("app") != "polydroid"
            or manifest.get("format") != 1
        ):
            raise ApiError(
                400,
                "backup_invalid",
                "Cette sauvegarde est illisible ou n'est pas une sauvegarde PolyDroid.",
            )
        instance_id = str(manifest.get("instance_id") or filename.split("__")[0])
        if not ID_RE.fullmatch(instance_id):
            raise ApiError(
                400,
                "backup_invalid",
                "Sauvegarde invalide : identifiant d'instance absent.",
            )
        with self._exclusive("restauration"):
            self._reconcile()
            try:
                meta = self._load_meta(instance_id)
            except ApiError as exc:
                raise ApiError(
                    404,
                    "instance_missing",
                    "L'instance d'origine de cette sauvegarde n'existe plus. Recréez une instance ou téléchargez l'archive.",
                ) from exc
            if self._is_locked(instance_id):
                raise ApiError(
                    409,
                    "instance_active",
                    "Arrêtez l'instance avant de restaurer une sauvegarde.",
                )
            self._verify_checksum(path)
            safety: dict[str, Any] | None = None
            if safety_backup:
                try:
                    safety = self._create_backup_locked(
                        meta,
                        "pre-restore",
                        suffix="avant-restauration",
                        notes="Créée automatiquement avant restauration",
                    )
                except ApiError as exc:
                    raise ApiError(
                        500,
                        "backup_failed",
                        f"Impossible de créer la sauvegarde de sécurité avant restauration : {exc.message}",
                    ) from exc

            inst_dir = self._inst_dir(instance_id)
            tmp = Path(tempfile.mkdtemp(prefix=".restore-", dir=str(inst_dir)))
            old_xdg = inst_dir / f".xdg-old-{secrets.token_hex(4)}"
            swapped = False
            xdg = self._xdg_dir(instance_id)
            try:
                try:
                    with tarfile.open(path, "r:gz") as tf:
                        self._extract_safely(tf, tmp)
                except (tarfile.TarError, OSError, EOFError) as exc:
                    raise ApiError(
                        400, "backup_invalid", f"Sauvegarde illisible : {exc}"
                    ) from exc
                extracted_xdg = tmp / "xdg"
                if not extracted_xdg.is_dir() or extracted_xdg.is_symlink():
                    raise ApiError(
                        400,
                        "backup_invalid",
                        "La sauvegarde ne contient pas de dossier de données valide.",
                    )
                if xdg.exists():
                    os.replace(xdg, old_xdg)
                os.replace(extracted_xdg, xdg)
                swapped = True

                new_identity = manifest.get("identity")
                if isinstance(new_identity, dict):
                    try:
                        clean_identity = validate_identity(new_identity)
                    except ValueError as exc:
                        raise ApiError(
                            400,
                            "backup_invalid",
                            f"Identité sauvegardée invalide : {exc}",
                        ) from exc
                    meta["identity"] = clean_identity
                    with contextlib.suppress(TypeError, ValueError):
                        meta["identity_revision"] = int(
                            manifest.get("identity_revision")
                            or meta.get("identity_revision")
                            or 1
                        )
                    if isinstance(manifest.get("identity_rotated_at"), str):
                        meta["identity_rotated_at"] = manifest["identity_rotated_at"]
                if "studio" in manifest:
                    meta["studio"] = studio.validate(manifest["studio"], meta)
                saved_settings = manifest.get("settings")
                if isinstance(saved_settings, dict):
                    for key in DEFAULT_SETTINGS:
                        if isinstance(saved_settings.get(key), bool):
                            meta["settings"][key] = saved_settings[key]
                meta["last_error"] = None
                with contextlib.suppress(OSError):
                    self._apps_cache_path(instance_id).unlink()
                self._save_meta(meta)
            except BaseException:
                if swapped:
                    with contextlib.suppress(OSError):
                        if xdg.exists():
                            shutil.rmtree(xdg, ignore_errors=True)
                        if old_xdg.exists():
                            os.replace(old_xdg, xdg)
                raise
            else:
                if old_xdg.exists():
                    shutil.rmtree(old_xdg, ignore_errors=True)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)

            self._invalidate_instance(instance_id)
            self._log_locked(
                f"Sauvegarde restaurée pour {meta['name']}"
                + (" (sauvegarde de sécurité créée)" if safety else ""),
                "restore",
                "success",
                meta=meta,
            )
            return {
                "restored": filename,
                "instance_id": instance_id,
                "safety_backup": safety,
            }

    def delete_backup(self, filename: str) -> dict[str, Any]:
        path = self._backup_path(filename)
        with self._exclusive("suppression de sauvegarde"):
            with contextlib.suppress(OSError):
                path.unlink()
            with contextlib.suppress(OSError):
                self._sidecar_path(path).unlink()
        return {"deleted": filename}

    # --------------------------------------------------------- réconciliation
    def _reconcile(self) -> None:
        st = self.runtime.status()
        if not st.get("available", True):
            # Statut Waydroid indisponible : ne pas finaliser à tort une session active.
            return
        running = bool(
            st.get("running")
            and st.get("container", "").upper() in ("RUNNING", "FROZEN")
        )
        with self._state_lock:
            active = copy.deepcopy(self.state.get("active"))
        if active and not running:
            self._finalize_active()

    def _is_active_id(self, instance_id: str) -> bool:
        with self._state_lock:
            active = self.state.get("active")
            if active and active.get("instance_id") == instance_id:
                return True
            transition = self._transition
            if transition and transition.get("instance_id") == instance_id:
                return True
        return False

    def _is_locked(self, instance_id: str) -> bool:
        return self._is_active_id(instance_id)

    def _finalize_active(self) -> None:
        with self._finalize_lock:
            with self._state_lock:
                active = copy.deepcopy(self.state.get("active"))
            if not active:
                return
            instance_id = active.get("instance_id")
            warnings: list[str] = []
            if active.get("helper_applied"):
                try:
                    self.helper.reset_identity()
                except (HelperUnavailable, HelperError) as exc:
                    warnings.append(f"identité réseau non restaurée ({exc})")
            if active.get("dnd_changed"):
                target = active.get("dnd_previous") == "on"
                try:
                    if self.dnd.set(target) != ("on" if target else "off"):
                        warnings.append("mode Ne pas déranger d'Omarchy non restauré")
                except Exception:
                    warnings.append("mode Ne pas déranger d'Omarchy non restauré")
            meta: dict[str, Any] | None = None
            if instance_id:
                try:
                    meta = self._load_meta(instance_id)
                    meta["seconds"] = meta.get("seconds", 0) + fleet.elapsed(
                        active.get("started_at")
                    )
                    meta["last_stopped_at"] = utcnow_iso()
                    self._save_meta(meta)
                    self._invalidate_live(instance_id)
                except ApiError:
                    meta = None
            proc = self._procs.pop(instance_id, None) if instance_id else None
            if proc is not None and proc.poll() is None:
                self._reap(proc)
            with self._state_lock:
                self.state["active"] = None
                if instance_id:
                    name = (meta or active).get("name") or "Instance"
                    message = f"{name} arrêtée"
                    if warnings:
                        message += " — " + " ; ".join(warnings)
                    self._append_activity_locked(
                        message,
                        "stop",
                        "warn" if warnings else "info",
                        meta=meta,
                        instance_id=instance_id,
                        instance_name=name,
                        color=(meta or active).get("color"),
                    )
                self._save_state_locked()

    def _actual_stop(self, meta: dict[str, Any]) -> None:
        instance_id = meta["id"]
        self._set_transition(instance_id, "stopping", meta["name"])
        self._log_locked(f"Arrêt de {meta['name']}…", "stop", "info", meta=meta)
        try:
            with self._state_lock:
                active = copy.deepcopy(self.state.get("active"))
            if not active:
                return
            proc = self._procs.get(instance_id)
            self.runtime.stop_session(self._xdg_dir(instance_id), timeout=20.0)
            stopped = self.runtime.wait_until_stopped(timeout=25.0)
            if not stopped:
                self.runtime.terminate_process(proc, timeout=6.0)
                if not self.runtime.wait_until_stopped(timeout=6.0):
                    raise ApiError(
                        500,
                        "stop_failed",
                        "Waydroid n'a pas répondu à la demande d'arrêt. Réessayez ou redémarrez waydroid-container.",
                    )
            self.runtime.terminate_process(proc, timeout=3.0)
            self._finalize_active()
        finally:
            self._clear_transition()

    # ------------------------------------------------------------- cycle de vie
    def start_instance(
        self, instance_id: str, open_ui: bool | None = None, switch: bool = False
    ) -> dict[str, Any]:
        if open_ui is not None:
            open_ui = _bool_param(open_ui, "open_ui")
        switch = _bool_param(switch, "switch")
        with self._exclusive("démarrage"):
            self._reconcile()
            meta = self._load_meta(instance_id)
            if not self.runtime.binary:
                raise ApiError(
                    400,
                    "waydroid_missing",
                    "Waydroid n'est pas installé sur cette machine.",
                )
            if not self.runtime.initialized():
                raise ApiError(
                    400,
                    "waydroid_not_initialized",
                    "Waydroid n'est pas initialisé. Lancez « waydroid init » une fois, puis réessayez.",
                )
            st = self.runtime.status()
            with self._state_lock:
                active = copy.deepcopy(self.state.get("active"))
            if st.get("running"):
                if active and active.get("instance_id") == instance_id:
                    if open_ui:
                        self._open_ui_process(instance_id)
                    return {"started": False, "already_running": True}
                if active and active.get("instance_id") != instance_id:
                    other_id = active["instance_id"]
                    try:
                        other_meta = self._load_meta(other_id)
                        other_name = other_meta["name"]
                    except ApiError:
                        other_meta = {
                            "id": other_id,
                            "name": active.get("name") or "une autre instance",
                        }
                        other_name = other_meta["name"]
                    if not switch:
                        raise ApiError(
                            409,
                            "instance_active",
                            f"« {other_name} » est déjà démarrée. Waydroid 1.6.3 ne permet qu'une seule session à la fois.",
                            active_instance_id=other_id,
                            active_name=other_name,
                        )
                    self._actual_stop(other_meta)
                    st = self.runtime.status()
                    if st.get("running"):
                        raise ApiError(
                            500,
                            "stop_failed",
                            "Impossible d'arrêter l'instance active avant de basculer.",
                        )
                else:
                    raise ApiError(
                        409,
                        "external_session",
                        "Une session Waydroid extérieure est active. Arrêtez-la avant de démarrer une instance PolyDroid.",
                    )
            elif active:
                self._finalize_active()

            if meta["settings"].get("auto_rotate"):
                self._rotate_locked(meta, auto=True)
                meta = self._load_meta(instance_id)
            if open_ui is None:
                open_ui = bool(meta["settings"].get("auto_open_ui", True))
            self._set_transition(instance_id, "starting", meta["name"])
            self._log_locked(
                f"Démarrage de {meta['name']}…", "start", "info", meta=meta
            )

            log_path = self._log_path(instance_id)
            xdg = self._xdg_dir(instance_id)
            helper_applied = False
            helper_warning: str | None = None
            dnd_changed = False
            dnd_previous: str | None = None
            dnd_warning: str | None = None
            proc: subprocess.Popen[Any] | None = None
            state_recorded = False
            try:
                try:
                    self.helper.apply_identity(instance_id, meta["identity"])
                    helper_applied = True
                except HelperUnavailable:
                    helper_warning = "Assistant privilégié non installé : MAC veth, série et profil d'appareil non appliqués."
                except HelperError as exc:
                    raise RuntimeError(f"Assistant privilégié : {exc}") from exc

                with self._state_lock:
                    dnd_setting = bool(
                        self.state.get("settings", {}).get("dnd_on_start", True)
                    )
                if dnd_setting:
                    previous = self.dnd.state()
                    if previous == "off":
                        result = self.dnd.set(True)
                        if result == "on":
                            dnd_changed = True
                            dnd_previous = "off"
                        else:
                            dnd_warning = "Notifications Omarchy : impossible d'activer le mode Ne pas déranger."
                    elif previous == "on":
                        dnd_previous = "on"
                    else:
                        dnd_warning = (
                            "Notifications Omarchy : shell Omarchy indisponible."
                        )

                studio.check_storage(self, instance_id)
                ensure_private_dir(xdg / "waydroid" / "data")
                profile = studio.validate(meta.get("studio", {}), meta)
                with studio.boot(profile):
                    wallpaper.apply(self, instance_id, profile)
                    clipboard = (
                        "no"
                        if profile.get("privateMode", True)
                        else profile.get("clipMode", profile.get("clipboard", False))
                    )
                    proc = self.runtime.start_session_process(xdg, log_path, clipboard)
                    with self._state_lock:
                        self._procs[instance_id] = proc
                    st = self.runtime.wait_until_running()
                if st is None:
                    tail = tail_text(log_path, max_lines=6)
                    message = (
                        "La session Waydroid n'a pas démarré dans le délai imparti."
                    )
                    if tail:
                        message += " Dernières lignes : " + " | ".join(
                            tail.splitlines()
                        )
                    raise RuntimeError(message)

                studio.session_guard(self, instance_id)()
                started_at = utcnow_iso()
                active_record = {
                    "instance_id": instance_id,
                    "name": meta["name"],
                    "color": meta["color"],
                    "started_at": started_at,
                    "pid": proc.pid,
                    "dnd_previous": dnd_previous,
                    "dnd_changed": dnd_changed,
                    "helper_applied": helper_applied,
                    "log_path": str(log_path),
                }
                meta["last_started_at"] = started_at
                meta["last_error"] = None
                self._save_meta(meta)
                with self._state_lock:
                    self.state["active"] = active_record
                    self._append_activity_locked(
                        f"{meta['name']} démarrée"
                        + (" (identité réseau appliquée)" if helper_applied else ""),
                        "start",
                        "success",
                        meta=meta,
                    )
                    self._save_state_locked()
                    state_recorded = True
                self._invalidate_live(instance_id)
                if helper_warning:
                    self._log_locked(helper_warning, "warning", "warn", meta=meta)
                if dnd_warning:
                    self._log_locked(dnd_warning, "warning", "warn", meta=meta)
                if open_ui:
                    with contextlib.suppress(Exception):
                        self._open_ui_process(instance_id)
                try:
                    errors = studio.after_start(self, meta)
                except Exception as error:
                    errors = [str(error)]
                for error in errors:
                    self._log_locked(error, "warning", "warn", meta=meta)
                return {
                    "errors": errors,
                    "started": True,
                    "helper_applied": helper_applied,
                    "helper_warning": helper_warning,
                    "dnd_changed": dnd_changed,
                    "dnd_warning": dnd_warning,
                }
            except Exception as exc:
                if proc is not None:
                    with contextlib.suppress(Exception):
                        self.runtime.stop_session(xdg, timeout=15.0)
                    if not self.runtime.wait_until_stopped(timeout=10.0):
                        self.runtime.terminate_process(proc, timeout=5.0)
                    else:
                        self.runtime.terminate_process(proc, timeout=3.0)
                    with self._state_lock:
                        self._procs.pop(instance_id, None)
                if state_recorded:
                    with self._state_lock:
                        current = self.state.get("active")
                        if current and current.get("instance_id") == instance_id:
                            self.state["active"] = None
                            self._save_state_locked()
                if helper_applied:
                    with contextlib.suppress(Exception):
                        self.helper.reset_identity()
                if dnd_changed:
                    with contextlib.suppress(Exception):
                        self.dnd.set(dnd_previous == "on")
                message = str(exc) or "Erreur inconnue"
                meta = self._safe_reload_meta(instance_id, meta)
                meta["last_error"] = message
                with contextlib.suppress(OSError):
                    self._save_meta(meta)
                self._log_locked(
                    f"Échec du démarrage de {meta['name']} : {message}",
                    "error",
                    "error",
                    meta=meta,
                )
                raise ApiError(
                    500, "start_failed", f"Échec du démarrage : {message}"
                ) from exc
            finally:
                self._clear_transition()

    def stop_instance(self, instance_id: str) -> dict[str, Any]:
        with self._exclusive("arrêt"):
            self._reconcile()
            meta = self._load_meta(instance_id)
            with self._state_lock:
                active = copy.deepcopy(self.state.get("active"))
            if not active:
                if self.runtime.status().get("running"):
                    raise ApiError(
                        409,
                        "external_session",
                        "Cette session Waydroid n'est pas gérée par PolyDroid. Arrêtez-la depuis le bandeau « session extérieure ».",
                    )
                return {"stopped": True, "already_stopped": True}
            if active.get("instance_id") != instance_id:
                try:
                    other_name = self._load_meta(active["instance_id"])["name"]
                except ApiError:
                    other_name = active.get("name") or "une autre instance"
                raise ApiError(
                    409,
                    "not_active",
                    f"L'instance active est « {other_name} », pas celle-ci.",
                )
            self._actual_stop(meta)
            return {"stopped": True}

    def stop_external(self) -> dict[str, Any]:
        with self._exclusive("arrêt de la session extérieure"):
            self._reconcile()
            with self._state_lock:
                active = copy.deepcopy(self.state.get("active"))
            if active:
                raise ApiError(
                    409,
                    "not_external",
                    "La session active est gérée par PolyDroid ; arrêtez son instance.",
                )
            if not self.runtime.status().get("running"):
                return {"stopped": True, "already_stopped": True}
            self._set_transition(None, "stopping", "Session extérieure")
            try:
                self.runtime.stop_session(None, timeout=20.0)
                if not self.runtime.wait_until_stopped(timeout=25.0):
                    raise ApiError(
                        500,
                        "stop_failed",
                        "La session Waydroid extérieure n'a pas répondu.",
                    )
                self._log_locked("Session Waydroid extérieure arrêtée", "stop", "info")
            finally:
                self._clear_transition()
            return {"stopped": True}

    def _open_ui_process(self, instance_id: str) -> None:
        proc = self.runtime.open_full_ui(
            self._xdg_dir(instance_id), self._log_path(instance_id)
        )
        self._reap(proc)

    def open_instance_ui(self, instance_id: str) -> dict[str, Any]:
        self._reconcile()
        meta = self._load_meta(instance_id)
        with self._state_lock:
            active = copy.deepcopy(self.state.get("active"))
            transition = copy.deepcopy(self._transition)
        if transition:
            raise ApiError(409, "busy", "Une opération est en cours sur les instances.")
        if not active or active.get("instance_id") != instance_id:
            raise ApiError(
                409, "not_running", f"« {meta['name']} » n'est pas démarrée."
            )
        if not self.runtime.status().get("running"):
            self._finalize_active()
            raise ApiError(
                409,
                "not_running",
                f"« {meta['name']} » n'est plus en cours d'exécution.",
            )
        self._open_ui_process(instance_id)
        return {"opened": True}

    def _reap(self, proc: subprocess.Popen[Any]) -> None:
        def _wait() -> None:
            with contextlib.suppress(Exception):
                proc.wait(timeout=3600)

        thread = threading.Thread(target=_wait, daemon=True)
        thread.start()
        self._reaper_threads = [t for t in self._reaper_threads if t.is_alive()] + [
            thread
        ]

    # ------------------------------------------------------------- instances
    def create_instance(
        self, name: str, color: str = "violet", notes: str = "", profile=None
    ) -> dict[str, Any]:
        clean_name = _clean_text(name, "nom", 40)
        if color not in COLORS:
            raise ApiError(400, "invalid_color", "Couleur invalide.")
        clean_notes = _clean_notes(notes)
        with self._exclusive("création"):
            existing = self._load_all_meta()
            if len(existing) >= MAX_INSTANCES:
                raise ApiError(
                    409,
                    "too_many_instances",
                    f"Limite de {MAX_INSTANCES} instances atteinte.",
                )
            if any(
                item["name"].casefold() == clean_name.casefold() for item in existing
            ):
                raise ApiError(
                    409,
                    "duplicate_name",
                    f"Une instance s'appelle déjà « {clean_name} ».",
                )
            instance_id = ""
            for _ in range(50):
                candidate = secrets.token_hex(4)
                if (
                    candidate != "00000000"
                    and not (self.instances_dir / candidate).exists()
                ):
                    instance_id = candidate
                    break
            if not instance_id:
                raise ApiError(
                    500, "id_failed", "Impossible de générer un identifiant d'instance."
                )
            now = utcnow_iso()
            identity = generate_identity(self._all_macs())
            meta = {
                "id": instance_id,
                "name": clean_name,
                "color": color,
                "notes": clean_notes,
                "created_at": now,
                "updated_at": now,
                "last_started_at": None,
                "last_stopped_at": None,
                "last_error": None,
                "settings": dict(DEFAULT_SETTINGS),
                "identity": identity,
                "identity_revision": 1,
                "identity_rotated_at": now,
                "rotation_count": 0,
            }
            if profile is not None:
                meta["studio"] = studio.validate(profile, meta)
            inst_dir = self._inst_dir(instance_id)
            try:
                ensure_private_dir(inst_dir)
                ensure_private_dir(inst_dir / "logs")
                ensure_private_dir(self._tmp_dir(instance_id))
                ensure_private_dir(self._xdg_dir(instance_id) / "waydroid" / "data")
                self._save_meta(meta)
            except OSError as exc:
                shutil.rmtree(inst_dir, ignore_errors=True)
                raise ApiError(
                    500, "create_failed", f"Impossible de créer les dossiers : {exc}"
                ) from exc
            self._invalidate_instance(instance_id)
            self._log_locked(
                f"Instance « {meta['name']} » créée", "create", "success", meta=meta
            )
            return meta

    def update_instance(
        self, instance_id: str, patch: dict[str, Any]
    ) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ApiError(400, "invalid_body", "Requête invalide.")
        allowed = {"name", "color", "notes", "settings"}
        unknown = set(patch) - allowed
        if unknown:
            raise ApiError(
                400,
                "invalid_field",
                "Champ non modifiable : " + ", ".join(sorted(unknown)),
            )
        with self._exclusive("modification"):
            meta = self._load_meta(instance_id)
            old_name = meta["name"]
            if "name" in patch:
                clean_name = _clean_text(patch["name"], "nom", 40)
                if any(
                    item["name"].casefold() == clean_name.casefold()
                    and item["id"] != instance_id
                    for item in self._load_all_meta()
                ):
                    raise ApiError(
                        409,
                        "duplicate_name",
                        f"Une instance s'appelle déjà « {clean_name} ».",
                    )
                meta["name"] = clean_name
            if "color" in patch:
                if patch["color"] not in COLORS:
                    raise ApiError(400, "invalid_color", "Couleur invalide.")
                meta["color"] = patch["color"]
            if "notes" in patch:
                meta["notes"] = _clean_notes(patch["notes"])
            if "settings" in patch:
                settings_patch = patch["settings"]
                if not isinstance(settings_patch, dict):
                    raise ApiError(400, "invalid_value", "Les réglages sont invalides.")
                for key in settings_patch:
                    if key not in DEFAULT_SETTINGS:
                        raise ApiError(400, "invalid_field", f"Réglage inconnu : {key}")
                    meta["settings"][key] = _bool_param(settings_patch[key], key)
            self._save_meta(meta)
            with self._state_lock:
                active = self.state.get("active")
                if active and active.get("instance_id") == instance_id:
                    active["name"] = meta["name"]
                    active["color"] = meta["color"]
                    self._save_state_locked()
            if meta["name"] != old_name:
                self._log_locked(
                    f"Instance renommée : « {old_name} » → « {meta['name']} »",
                    "edit",
                    "info",
                    meta=meta,
                )
            return meta

    def delete_instance(self, instance_id: str, backup: bool = False) -> dict[str, Any]:
        backup = _bool_param(backup, "backup")
        with self._exclusive("suppression"):
            self._reconcile()
            meta = self._load_meta(instance_id)
            if self._is_locked(instance_id):
                raise ApiError(
                    409, "instance_active", "Arrêtez l'instance avant de la supprimer."
                )
            backup_summary: dict[str, Any] | None = None
            if backup:
                backup_summary = self._create_backup_locked(
                    meta,
                    "pre-delete",
                    suffix="avant-suppression",
                    notes="Créée automatiquement avant suppression",
                )
            inst_dir = self._inst_dir(instance_id)
            try:
                shutil.rmtree(inst_dir)
            except PermissionError:
                from .admin import session

                try:
                    with session.request(
                        "delete",
                        {
                            "instance": instance_id,
                            "instances_root": str(self.instances_dir),
                        },
                    ):
                        pass
                except Exception as exc:
                    raise ApiError(
                        500, "delete_failed", f"Suppression impossible : {exc}"
                    ) from exc
            except OSError as exc:
                raise ApiError(
                    500, "delete_failed", f"Suppression impossible : {exc}"
                ) from exc
            self._invalidate_instance(instance_id)
            self._procs.pop(instance_id, None)
            self._log_locked(
                f"Instance « {meta['name']} » supprimée"
                + (" — sauvegarde conservée" if backup_summary else ""),
                "delete",
                "warn",
                instance_id=instance_id,
                instance_name=meta["name"],
                color=meta["color"],
            )
            return {"deleted": instance_id, "backup": backup_summary}

    # -------------------------------------------------------------- identité
    def _rotate_locked(
        self, meta: dict[str, Any], auto: bool = False
    ) -> dict[str, Any]:
        instance_id = meta["id"]
        existing_macs = self._all_macs(exclude_id=instance_id)
        new_identity = generate_identity(existing_macs)
        data_dir = self._data_dir(instance_id)
        new_gsf = _new_gsf_id()
        report = rotate_data_identity(data_dir, new_identity["seed"], new_gsf)
        meta["identity"] = new_identity
        meta["identity_revision"] = int(meta.get("identity_revision") or 1) + 1
        meta["identity_rotated_at"] = utcnow_iso()
        meta["rotation_count"] = int(meta.get("rotation_count") or 0) + 1
        meta["last_error"] = None
        self._save_meta(meta)
        self._invalidate_instance(instance_id)
        live = inspect_identity(data_dir)
        self._live_cache[instance_id] = (
            data_dir,
            time.monotonic(),
            copy.deepcopy(live),
        )
        data_changed = bool(report["ssaid_rows"] or report["gsf_updated"])
        if auto:
            message = f"Rotation automatique de l'identité de {meta['name']}"
        else:
            message = f"Identité pivotée pour {meta['name']}"
        if data_changed:
            message += " (profil appareil, SSAID et GSF ID)"
        else:
            message += " (profil appareil ; SSAID/GSF générés par Android au premier démarrage)"
        self._log_locked(
            message, "identity", "warn" if report["warnings"] else "success", meta=meta
        )
        return {
            "instance_id": instance_id,
            "revision": meta["identity_revision"],
            "rotated_at": meta["identity_rotated_at"],
            "rotation_count": meta["rotation_count"],
            "auto": auto,
            "report": report,
            "live_identity": live,
        }

    def rotate_identity(self, instance_id: str) -> dict[str, Any]:
        with self._exclusive("rotation d'identité"):
            self._reconcile()
            meta = self._load_meta(instance_id)
            if self._is_locked(instance_id):
                raise ApiError(
                    409,
                    "instance_active",
                    "Arrêtez l'instance avant de faire tourner son identité. Android doit être hors tension pour modifier ses identifiants sans risque.",
                )
            return self._rotate_locked(meta, auto=False)

    def instance_log(self, instance_id: str) -> dict[str, Any]:
        meta = self._load_meta(instance_id)
        return {
            "instance_id": instance_id,
            "name": meta["name"],
            "path": str(self._log_path(instance_id)),
            "text": tail_text(
                self._log_path(instance_id), max_lines=160, max_bytes=40000
            ),
        }

    # ------------------------------------------------------------ applications
    def _save_apps_cache(self, instance_id: str, apps: list[dict[str, Any]]) -> None:
        atomic_write_json(
            self._apps_cache_path(instance_id),
            {"fetched_at": utcnow_iso(), "apps": apps},
            mode=0o600,
        )

    def _read_apps_cache(self, instance_id: str) -> dict[str, Any]:
        data = read_json(self._apps_cache_path(instance_id), None)
        if not isinstance(data, dict) or not isinstance(data.get("apps"), list):
            return {"fetched_at": None, "apps": []}
        return {"fetched_at": data.get("fetched_at"), "apps": data["apps"]}

    def _ensure_running(self, meta: dict[str, Any]) -> None:
        instance_id = meta["id"]
        with self._state_lock:
            active = copy.deepcopy(self.state.get("active"))
            transition = copy.deepcopy(self._transition)
        if transition:
            raise ApiError(
                409, "busy", "Une opération est en cours sur cette instance."
            )
        if not active or active.get("instance_id") != instance_id:
            raise ApiError(
                409, "not_running", f"« {meta['name']} » n'est pas démarrée."
            )
        if not self.runtime.status().get("running"):
            self._finalize_active()
            raise ApiError(
                409,
                "not_running",
                f"« {meta['name']} » n'est plus en cours d'exécution.",
            )

    def apps_list(self, instance_id: str, refresh: bool = True) -> dict[str, Any]:
        meta = self._load_meta(instance_id)
        with self._state_lock:
            active = copy.deepcopy(self.state.get("active"))
        running = bool(
            active
            and active.get("instance_id") == instance_id
            and self.runtime.status().get("running")
        )
        cache = self._read_apps_cache(instance_id)
        if not running:
            return {
                "running": False,
                "apps": [],
                "cached": cache["apps"],
                "fetched_at": cache["fetched_at"],
                "message": "Démarrez l'instance pour lister et gérer ses applications.",
            }
        if not refresh and cache["apps"]:
            return {
                "running": True,
                "apps": cache["apps"],
                "fetched_at": cache["fetched_at"],
            }
        ok, apps, err = self.runtime.app_list(self._xdg_dir(instance_id))
        if not ok:
            raise ApiError(
                502,
                "app_list_failed",
                "Impossible de lister les applications : " + summarize_error(err),
            )
        self._save_apps_cache(instance_id, apps)
        return {"running": True, "apps": apps, "fetched_at": utcnow_iso()}

    def ensure_apps_running(self, instance_id: str) -> dict[str, Any]:
        meta = self._load_meta(instance_id)
        self._ensure_running(meta)
        return meta

    def new_upload_path(self, instance_id: str) -> Path:
        self._validate_id(instance_id)
        tmp_dir = ensure_private_dir(self._tmp_dir(instance_id))
        return tmp_dir / f"upload-{secrets.token_hex(6)}.apk"

    def install_apk(
        self, instance_id: str, apk_path: Path, original_name: str | None = None
    ) -> dict[str, Any]:
        apk_path = Path(apk_path)
        try:
            with self._exclusive("installation d'application"):
                self._reconcile()
                meta = self._load_meta(instance_id)
                self._ensure_running(meta)
                try:
                    with open(apk_path, "rb") as fh:
                        magic = fh.read(4)
                    size = apk_path.stat().st_size
                except OSError as exc:
                    raise ApiError(
                        400, "upload_missing", f"Fichier APK introuvable : {exc}"
                    ) from exc
                if size <= 0:
                    raise ApiError(400, "empty_apk", "Le fichier APK est vide.")
                if magic != b"PK\x03\x04":
                    raise ApiError(
                        400,
                        "invalid_apk",
                        "Le fichier choisi n'est pas un APK Android valide (archive ZIP attendue).",
                    )
                studio.session_guard(self, instance_id)()
                ok, message = self.runtime.app_install(
                    self._xdg_dir(instance_id), apk_path, timeout=300.0
                )
                if not ok:
                    raise ApiError(
                        502,
                        "app_install_failed",
                        "Échec de l'installation : " + summarize_error(message),
                    )
                safe_name = ""
                if original_name:
                    safe_name = "".join(
                        ch
                        for ch in os.path.basename(original_name)
                        if 32 <= ord(ch) < 127
                    )[:80]
                self._log_locked(
                    f"Application installée dans « {meta['name']} »"
                    + (f" ({safe_name})" if safe_name else ""),
                    "app",
                    "success",
                    meta=meta,
                )
                ok_list, apps, _err = self.runtime.app_list(self._xdg_dir(instance_id))
                if ok_list:
                    self._save_apps_cache(instance_id, apps)
                self._invalidate_size(instance_id)
                return {"installed": True, "apps": apps if ok_list else None}
        finally:
            with contextlib.suppress(OSError):
                apk_path.unlink()

    def launch_app(self, instance_id: str, package: str) -> dict[str, Any]:
        if not isinstance(package, str) or not PACKAGE_RE.fullmatch(package):
            raise ApiError(400, "invalid_package", "Nom de paquet Android invalide.")
        with self._exclusive("lancement d'application"):
            self._reconcile()
            meta = self._load_meta(instance_id)
            self._ensure_running(meta)
            if (
                meta.get("studio", {}).get("windowMode") == "unified"
                and self.runtime.binary == "/usr/bin/waydroid"
            ):
                studio.session_guard(self, instance_id)()
                result = subprocess.run(
                    [
                        "/usr/bin/python3",
                        str(studio.ROOT / "scripts/unified.py"),
                        "app",
                        "launch",
                        package,
                    ],
                    env=self.runtime._env(self._xdg_dir(instance_id)),
                    capture_output=True,
                    timeout=35,
                    text=True,
                )
                ok, message = result.returncode == 0, result.stderr
            else:
                ok, message = self.runtime.app_launch(
                    self._xdg_dir(instance_id), package
                )
            if not ok:
                raise ApiError(
                    502,
                    "app_launch_failed",
                    "Impossible de lancer l'application : " + summarize_error(message),
                )
            return {"launched": package}

    def remove_app(self, instance_id: str, package: str) -> dict[str, Any]:
        if not isinstance(package, str) or not PACKAGE_RE.fullmatch(package):
            raise ApiError(400, "invalid_package", "Nom de paquet Android invalide.")
        with self._exclusive("désinstallation d'application"):
            self._reconcile()
            meta = self._load_meta(instance_id)
            self._ensure_running(meta)
            ok, message = self.runtime.app_remove(self._xdg_dir(instance_id), package)
            if not ok:
                raise ApiError(
                    502,
                    "app_remove_failed",
                    "Impossible de désinstaller l'application : "
                    + summarize_error(message),
                )
            self._log_locked(
                f"Application {package} désinstallée de « {meta['name']} »",
                "app",
                "info",
                meta=meta,
            )
            ok_list, apps, _err = self.runtime.app_list(self._xdg_dir(instance_id))
            if ok_list:
                self._save_apps_cache(instance_id, apps)
            self._invalidate_size(instance_id)
            return {"removed": package, "apps": apps if ok_list else None}

    # -------------------------------------------------------- réglages / DND
    def set_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict) or "dnd_on_start" not in patch:
            raise ApiError(400, "invalid_body", "Réglage « dnd_on_start » attendu.")
        enabled = _bool_param(patch["dnd_on_start"], "dnd_on_start")
        with self._exclusive("réglage"):
            with self._state_lock:
                changed = self.state["settings"].get("dnd_on_start") != enabled
                self.state["settings"]["dnd_on_start"] = enabled
                if changed:
                    self._append_activity_locked(
                        "Silence automatique des notifications Omarchy "
                        + ("activé" if enabled else "désactivé"),
                        "settings",
                        "info",
                    )
                self._save_state_locked()
        return {"dnd_on_start": enabled}

    def set_dnd(self, enabled: bool) -> dict[str, Any]:
        enabled = _bool_param(enabled, "enabled")
        with self._exclusive("notifications"):
            status = self.dnd.status()
            if not status.get("available"):
                raise ApiError(
                    503,
                    "omarchy_unavailable",
                    "Le mode Ne pas déranger d'Omarchy n'est pas accessible : "
                    + (status.get("error") or "omarchy-shell indisponible")
                    + ".",
                )
            result = self.dnd.set(enabled)
            if result != ("on" if enabled else "off"):
                raise ApiError(
                    502,
                    "dnd_failed",
                    "Omarchy n'a pas confirmé le changement du mode Ne pas déranger.",
                )
            with self._state_lock:
                self._append_activity_locked(
                    "Notifications Omarchy : mode Ne pas déranger "
                    + ("activé" if enabled else "désactivé"),
                    "notifications",
                    "info",
                )
                self._save_state_locked()
        return {"dnd": result}

    # ---------------------------------------------------------------- overview
    def overview(self) -> dict[str, Any]:
        self._reconcile()
        st = self.runtime.status()
        runtime_info = self._probe_runtime()
        running = bool(st.get("running"))
        with self._state_lock:
            active_record = copy.deepcopy(self.state.get("active"))
            active_running = bool(
                active_record and running and active_record.get("instance_id")
            )
            external = bool(running and not active_record)
            settings = copy.deepcopy(self.state.get("settings", {}))
            activity = copy.deepcopy(self.state.get("activity", [])[:24])
            transition = copy.deepcopy(self._transition)
        active_id = active_record["instance_id"] if active_running else None
        runtime_info["session"] = {
            "running": running,
            "container": st.get("container"),
            "external": external,
            "ip": st.get("ip"),
            "error": None
            if not st.get("error") or st.get("available", True)
            else st.get("error"),
        }
        if transition:
            runtime_info["session"]["transition"] = copy.deepcopy(transition)

        runtime_ready = bool(
            runtime_info["waydroid"]["available"]
            and runtime_info["waydroid"]["initialized"]
        )
        runtime_reason = None
        if not runtime_info["waydroid"]["available"]:
            runtime_reason = "Waydroid est introuvable sur cette machine."
        elif not runtime_info["waydroid"]["initialized"]:
            runtime_reason = "Waydroid n'est pas initialisé (lancez « waydroid init »)."

        metas = self._load_all_meta()
        instances: list[dict[str, Any]] = []
        active_name: str | None = None
        active_color: str | None = None
        for meta in metas:
            iid = meta["id"]
            if iid == active_id:
                active_name = meta["name"]
                active_color = meta["color"]
            data_dir = self._data_dir(iid)
            live = self._live_identity(iid, data_dir)
            size = self._dir_size(iid, data_dir)
            app_cache = self._read_apps_cache(iid)
            backup_files = self._backup_files_for(iid)
            latest_backup = None
            if backup_files:
                latest_path = backup_files[0]
                try:
                    latest_backup = {
                        "filename": latest_path.name,
                        "size_bytes": latest_path.stat().st_size,
                        "created_at": datetime_from_timestamp(
                            latest_path.stat().st_mtime
                        ),
                    }
                except OSError:
                    latest_backup = None

            own_transition = (
                transition
                if transition and transition.get("instance_id") == iid
                else None
            )
            any_transition = transition is not None
            is_active = active_id == iid
            if own_transition:
                status = own_transition["status"]
                status_label = "Démarrage…" if status == "starting" else "Arrêt…"
            elif is_active:
                status, status_label = "running", "En cours"
            else:
                status, status_label = "stopped", "Arrêtée"

            locked = is_active or any_transition
            switch_needed = bool(active_id and active_id != iid)
            blocked_reason = None
            if not runtime_ready:
                blocked_reason = runtime_reason
            elif any_transition and not own_transition:
                blocked_reason = "Une opération est en cours."
            elif external:
                blocked_reason = "Une session Waydroid extérieure est active."
            elif is_active:
                blocked_reason = "Cette instance est déjà démarrée."

            instances.append(
                {
                    "id": iid,
                    "name": meta["name"],
                    "color": meta["color"],
                    "notes": meta.get("notes", ""),
                    "status": status,
                    "studio": meta.get("studio", {}),
                    "status_label": status_label,
                    "active": is_active,
                    "created_at": meta.get("created_at"),
                    "updated_at": meta.get("updated_at"),
                    "last_started_at": meta.get("last_started_at"),
                    "last_stopped_at": meta.get("last_stopped_at"),
                    "last_error": meta.get("last_error"),
                    "seconds": meta.get("seconds", 0)
                    + (
                        fleet.elapsed(active_record.get("started_at"))
                        if is_active
                        else 0
                    ),
                    "os_locked": bool(
                        meta.get("last_started_at") or meta.get("os_locked")
                    ),
                    "active_since": active_record.get("started_at")
                    if is_active
                    else None,
                    "settings": copy.deepcopy(meta["settings"]),
                    "identity": identity_for_display(meta["identity"], live),
                    "identity_revision": meta.get("identity_revision", 1),
                    "identity_rotated_at": meta.get("identity_rotated_at"),
                    "rotation_count": meta.get("rotation_count", 0),
                    "live_identity": live,
                    "data_path": str(data_dir),
                    "data_exists": data_dir.is_dir(),
                    "size_bytes": size,
                    "size_label": human_bytes(size),
                    "apps_count": len(app_cache["apps"])
                    if app_cache.get("fetched_at")
                    else None,
                    "apps_fetched_at": app_cache.get("fetched_at"),
                    "backups_count": len(backup_files),
                    "latest_backup": latest_backup,
                    "can_start": bool(
                        runtime_ready
                        and not is_active
                        and not any_transition
                        and not external
                    ),
                    "can_stop": bool(is_active and not any_transition),
                    "can_open": bool(is_active and not any_transition),
                    "can_backup": bool(not locked),
                    "can_rotate": bool(not locked),
                    "can_delete": bool(not locked),
                    "switch_needed": switch_needed,
                    "blocked_reason": blocked_reason,
                }
            )

        active_summary: dict[str, Any] | None = None
        if active_id:
            active_summary = {
                "instance_id": active_id,
                "name": active_name or active_record.get("name"),
                "color": active_color or active_record.get("color"),
                "started_at": active_record.get("started_at"),
                "ip": st.get("ip"),
                "external": False,
                "dnd_changed": bool(active_record.get("dnd_changed")),
                "dnd_previous": active_record.get("dnd_previous"),
                "helper_applied": bool(active_record.get("helper_applied")),
            }
        elif external:
            active_summary = {
                "instance_id": None,
                "name": "Session Waydroid extérieure",
                "color": "amber",
                "started_at": None,
                "ip": st.get("ip"),
                "external": True,
                "dnd_changed": False,
                "dnd_previous": None,
                "helper_applied": False,
            }

        backup_count, backup_bytes = self._backup_usage()
        return {
            "app": {"name": APP_NAME, "version": __version__},
            "magisk_overlay": studio.magisk_overlay(self.runtime.workdir),
            "runtime": runtime_info,
            "instances": instances,
            "active": active_summary,
            "backups": {
                "count": backup_count,
                "total_bytes": backup_bytes,
                "total_label": human_bytes(backup_bytes),
            },
            "activity": activity,
            "operation": transition,
            "settings": {"dnd_on_start": bool(settings.get("dnd_on_start", True))},
        }


def datetime_from_timestamp(ts: float) -> str:
    from datetime import datetime, timezone

    return (
        datetime.fromtimestamp(ts, tz=timezone.utc).replace(microsecond=0).isoformat()
    )


def summarize_error(text: str, limit: int = 320) -> str:
    clean = " ".join((text or "").split())
    if not clean:
        return "erreur inconnue"
    return clean[-limit:] if len(clean) > limit else clean


def atomic_write_text_mode(path: Path, text: str, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(fd)
        raise
