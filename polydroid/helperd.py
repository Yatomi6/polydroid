#!/usr/bin/env python3
"""Assistant privilégié PolyDroid — périmètre volontairement très étroit.

Le service tourne en root via systemd et n'accepte que l'UID propriétaire
inscrit dans /etc/polydroid/owner. Il ne sait faire que deux choses, et
uniquement quand le conteneur Waydroid est arrêté :

1. appliquer une identité d'appareil (MAC veth, nom d'hôte, propriétés
   ro.product.waydroid.*, série, MAC Wi-Fi/Bluetooth déclaratives) dans
   /var/lib/waydroid/waydroid_base.prop et la configuration LXC ;
2. retirer ce bloc et restaurer les valeurs d'origine.

Aucune commande shell arbitraire n'est exécutée à partir des données reçues.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_SOCKET = "/run/polydroid/helper.sock"
DEFAULT_WAYDROID_DIR = "/var/lib/waydroid"
DEFAULT_STATE_DIR = "/var/lib/polydroid"
DEFAULT_OWNER_FILE = "/etc/polydroid/owner"
DEFAULT_LXC_INFO = "/usr/bin/lxc-info"

MARK_BEGIN = "# >>> polydroid identity"
MARK_END = "# <<< polydroid identity"

INSTANCE_ID_RE = re.compile(r"^[0-9a-f]{8}$")
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")
SERIAL_RE = re.compile(r"^[A-Z0-9]{8,16}$")
HOSTNAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,30}$")
LABEL_RE = re.compile(r"^[A-Za-z0-9 _.-]{1,32}$")
CODE_RE = re.compile(r"^[a-z0-9_]{1,32}$")
HWADDR_RE = re.compile(r"^(\s*lxc\.(?:net\.0\.hwaddr|network\.hwaddr)\s*=\s*)(.*?)\s*$")
UTS_RE = re.compile(r"^(\s*lxc\.uts(?:\.name|name)\s*=\s*)(.*?)\s*$")

IDENTITY_KEYS = (
    "seed", "veth_mac", "wifi_mac", "bt_mac", "serial", "hostname",
    "brand", "manufacturer", "model", "device", "product",
)


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def validate_identity(identity: Any) -> dict[str, str]:
    if not isinstance(identity, dict):
        raise ValueError("Identité invalide")
    missing = [key for key in IDENTITY_KEYS if key not in identity]
    if missing:
        raise ValueError("Champs d'identité manquants : " + ", ".join(missing))
    result = {key: str(identity[key]) for key in IDENTITY_KEYS}
    if not re.fullmatch(r"[0-9a-f]{64}", result["seed"]):
        raise ValueError("Graine SSAID invalide")
    for key in ("veth_mac", "wifi_mac", "bt_mac"):
        value = result[key].lower()
        if not MAC_RE.fullmatch(value):
            raise ValueError(f"Adresse MAC invalide : {key}")
        if (int(value[:2], 16) & 0x03) != 0x02:
            raise ValueError(f"Adresse MAC non locale ou non unicast : {key}")
        result[key] = value
        if result[key] == "00:00:00:00:00:00":
            raise ValueError("Adresse MAC nulle interdite")
    if not SERIAL_RE.fullmatch(result["serial"]):
        raise ValueError("Numéro de série invalide")
    if not HOSTNAME_RE.fullmatch(result["hostname"]):
        raise ValueError("Nom d'hôte invalide")
    for key in ("brand", "manufacturer", "model"):
        if not LABEL_RE.fullmatch(result[key]):
            raise ValueError(f"Propriété {key} invalide")
    for key in ("device", "product"):
        if not CODE_RE.fullmatch(result[key]):
            raise ValueError(f"Propriété {key} invalide")
    return result


# ---------------------------------------------------------------------------
# Transformations de fichiers (fonctions pures, testables sans root)
# ---------------------------------------------------------------------------

def strip_identity_block(text: str) -> str:
    lines: list[str] = []
    skipping = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(MARK_BEGIN):
            skipping = True
            continue
        if stripped.startswith(MARK_END):
            skipping = False
            continue
        if not skipping:
            lines.append(line)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n" if lines else ""


def identity_props(identity: dict[str, str], instance_id: str) -> list[str]:
    return [
        f"{MARK_BEGIN}: {instance_id} >>>",
        f"ro.product.waydroid.brand={identity['brand']}",
        f"ro.product.waydroid.manufacturer={identity['manufacturer']}",
        f"ro.product.waydroid.model={identity['model']}",
        f"ro.product.waydroid.device={identity['device']}",
        f"ro.product.waydroid.name={identity['product']}",
        f"ro.serialno={identity['serial']}",
        f"ro.boot.serialno={identity['serial']}",
        f"ro.boot.wifimacaddr={identity['wifi_mac']}",
        f"ro.boot.btmacaddr={identity['bt_mac']}",
        f"net.hostname={identity['hostname']}",
        f"{MARK_END} <<<",
    ]


def render_base_prop(current_text: str, identity: dict[str, str], instance_id: str) -> str:
    base = strip_identity_block(current_text).rstrip("\n")
    block = "\n".join(identity_props(identity, instance_id))
    return (base + "\n" if base else "") + block + "\n"


def extract_runtime_values(config_text: str) -> dict[str, str | None]:
    values: dict[str, str | None] = {"hwaddr": None, "uts": None}
    for line in config_text.splitlines():
        match = HWADDR_RE.match(line)
        if match:
            values["hwaddr"] = match.group(2).strip()
        match = UTS_RE.match(line)
        if match:
            values["uts"] = match.group(2).strip()
    return values


def patch_lxc_config(config_text: str, mac: str, hostname: str) -> str:
    lines = config_text.splitlines()
    hw_count = 0
    uts_count = 0
    patched: list[str] = []
    for line in lines:
        match = HWADDR_RE.match(line)
        if match:
            patched.append(match.group(1) + mac)
            hw_count += 1
            continue
        match = UTS_RE.match(line)
        if match:
            patched.append(match.group(1) + hostname)
            uts_count += 1
            continue
        patched.append(line)
    if hw_count == 0:
        raise ValueError("Ligne lxc.net.0.hwaddr introuvable dans la configuration LXC")
    if uts_count == 0:
        raise ValueError("Ligne lxc.uts.name introuvable dans la configuration LXC")
    return "\n".join(patched) + ("\n" if config_text.endswith("\n") else "")


def _atomic_write(path: Path, text: str, mode: int) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        with contextlib.suppress(OSError):
            dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(fd)
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def _mode(path: Path, default: int = 0o644) -> int:
    try:
        return path.stat().st_mode & 0o777
    except OSError:
        return default


def _read_runtime_state(state_file: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("original"), dict):
            return data
    except (OSError, ValueError):
        pass
    return None


def apply_to_files(
    waydroid_dir: Path,
    state_dir: Path,
    instance_id: str,
    identity: dict[str, Any],
) -> dict[str, Any]:
    if not INSTANCE_ID_RE.fullmatch(instance_id):
        raise ValueError("Identifiant d'instance invalide")
    clean = validate_identity(identity)
    waydroid_dir = Path(waydroid_dir)
    base_prop = waydroid_dir / "waydroid_base.prop"
    lxc_config = waydroid_dir / "lxc" / "waydroid" / "config"
    if not base_prop.is_file() or base_prop.is_symlink():
        raise FileNotFoundError(f"Fichier introuvable : {base_prop}")
    if not lxc_config.is_file() or lxc_config.is_symlink():
        raise FileNotFoundError(f"Configuration LXC introuvable : {lxc_config}")
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    state_file = state_dir / "runtime.json"

    current_prop = base_prop.read_text(encoding="utf-8")
    current_cfg = lxc_config.read_text(encoding="utf-8")
    previous = _read_runtime_state(state_file)
    if previous is not None:
        original = {
            "hwaddr": str(previous["original"].get("hwaddr") or ""),
            "uts": str(previous["original"].get("uts") or ""),
        }
        if not original["hwaddr"] or not original["uts"]:
            previous = None
    if previous is None:
        extracted = extract_runtime_values(current_cfg)
        if not extracted["hwaddr"] or not extracted["uts"]:
            raise ValueError("Impossible de relever les valeurs LXC d'origine (hwaddr / uts.name)")
        original = {"hwaddr": extracted["hwaddr"], "uts": extracted["uts"]}
        # Enregistre d'abord l'origine pour rendre l'opération reprenable.
        _atomic_write(
            state_file,
            json.dumps({"original": original, "applied_instance": None}, indent=2) + "\n",
            0o600,
        )

    new_prop = render_base_prop(current_prop, clean, instance_id)
    new_cfg = patch_lxc_config(current_cfg, clean["veth_mac"], clean["hostname"])
    _atomic_write(base_prop, new_prop, _mode(base_prop, 0o644))
    _atomic_write(lxc_config, new_cfg, _mode(lxc_config, 0o644))
    state = {
        "original": original,
        "applied_instance": instance_id,
        "applied_at": utcnow_iso(),
        "applied_hwaddr": clean["veth_mac"],
        "applied_uts": clean["hostname"],
    }
    _atomic_write(state_file, json.dumps(state, indent=2) + "\n", 0o600)
    return {"applied_instance": instance_id, "hwaddr": clean["veth_mac"], "uts_name": clean["hostname"]}


def reset_files(waydroid_dir: Path, state_dir: Path) -> dict[str, Any]:
    waydroid_dir = Path(waydroid_dir)
    state_dir = Path(state_dir)
    state_file = state_dir / "runtime.json"
    previous = _read_runtime_state(state_file)
    base_prop = waydroid_dir / "waydroid_base.prop"
    lxc_config = waydroid_dir / "lxc" / "waydroid" / "config"
    prop_changed = False
    cfg_changed = False

    if base_prop.is_file() and not base_prop.is_symlink():
        current = base_prop.read_text(encoding="utf-8")
        stripped = strip_identity_block(current)
        if stripped != current:
            _atomic_write(base_prop, stripped, _mode(base_prop, 0o644))
            prop_changed = True

    if previous is not None and lxc_config.is_file() and not lxc_config.is_symlink():
        original = previous.get("original") or {}
        mac = str(original.get("hwaddr") or "")
        uts = str(original.get("uts") or "")
        if MAC_RE.fullmatch(mac) and uts:
            current_cfg = lxc_config.read_text(encoding="utf-8")
            try:
                restored = patch_lxc_config(current_cfg, mac, uts)
                if restored != current_cfg:
                    _atomic_write(lxc_config, restored, _mode(lxc_config, 0o644))
                    cfg_changed = True
            except ValueError:
                pass

    if state_file.exists():
        with contextlib.suppress(OSError):
            state_file.unlink()
    return {"prop_changed": prop_changed, "config_changed": cfg_changed}


# ---------------------------------------------------------------------------
# Service socket
# ---------------------------------------------------------------------------

class HelperDaemon:
    def __init__(
        self,
        socket_path: str = DEFAULT_SOCKET,
        waydroid_dir: str = DEFAULT_WAYDROID_DIR,
        state_dir: str = DEFAULT_STATE_DIR,
        owner_file: str = DEFAULT_OWNER_FILE,
        lxc_info_bin: str = DEFAULT_LXC_INFO,
        skip_lxc_check: bool = False,
    ):
        self.socket_path = Path(socket_path)
        self.waydroid_dir = Path(waydroid_dir)
        self.state_dir = Path(state_dir)
        self.owner_file = Path(owner_file)
        self.lxc_info_bin = lxc_info_bin
        self.skip_lxc_check = skip_lxc_check
        self._stop = threading.Event()
        self._server: socket.socket | None = None

    # -- autorisation -----------------------------------------------------
    def owner_uid(self) -> int:
        try:
            raw = self.owner_file.read_text(encoding="utf-8").strip()
            uid = int(raw)
            if uid <= 0 or uid > 2**31 - 2:
                return -1
            return uid
        except (OSError, ValueError):
            return -1

    def lxc_state(self) -> str:
        if self.skip_lxc_check:
            return "STOPPED"
        lxc_info = shutil.which("lxc-info") or self.lxc_info_bin
        try:
            proc = subprocess.run(
                [self.lxc_info_bin if os.path.exists(self.lxc_info_bin) else lxc_info,
                 "-P", str(self.waydroid_dir / "lxc"), "-n", "waydroid", "-sH"],
                capture_output=True, text=True, timeout=6, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return "UNKNOWN"
        value = (proc.stdout or "").strip().upper()
        if proc.returncode != 0 or not value:
            return "UNKNOWN"
        return value

    def ensure_stopped(self) -> None:
        state = self.lxc_state()
        if state != "STOPPED":
            raise RuntimeError(
                "Le conteneur Waydroid doit être arrêté pour modifier son identité "
                f"(état actuel : {state})."
            )

    # -- requêtes ---------------------------------------------------------
    def handle(self, payload: dict[str, Any], peer_uid: int) -> dict[str, Any]:
        try:
            owner = self.owner_uid()
            if owner <= 0:
                raise PermissionError("Propriétaire non configuré (/etc/polydroid/owner)")
            if peer_uid != owner:
                raise PermissionError("Accès refusé : cet assistant appartient à un autre utilisateur")
            action = payload.get("action")
            if action == "ping":
                return {"ok": True, "service": "polydroid-helper", "version": 1}
            if action == "status":
                state = _read_runtime_state(self.state_dir / "runtime.json")
                return {
                    "ok": True,
                    "applied": bool(state and state.get("applied_instance")),
                    "applied_instance": (state or {}).get("applied_instance"),
                    "lxc_state": self.lxc_state(),
                }
            if action == "apply_identity":
                instance_id = str(payload.get("instance_id") or "")
                identity = payload.get("identity")
                self.ensure_stopped()
                result = apply_to_files(self.waydroid_dir, self.state_dir, instance_id, identity)
                return {"ok": True, **result}
            if action == "reset_identity":
                self.ensure_stopped()
                result = reset_files(self.waydroid_dir, self.state_dir)
                return {"ok": True, **result}
            raise ValueError("Action inconnue")
        except (ValueError, PermissionError, RuntimeError, OSError) as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # garde-fou : ne jamais laisser le service planter
            return {"ok": False, "error": f"Erreur interne : {exc}"}

    def _serve_client(self, conn: socket.socket) -> None:
        with conn:
            try:
                conn.settimeout(5.0)
                creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
                _pid, peer_uid, _gid = struct.unpack("3i", creds)
                chunks: list[bytes] = []
                total = 0
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > 131072:
                        raise ValueError("Requête trop volumineuse")
                    chunks.append(chunk)
                    if b"\n" in chunk:
                        break
                raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
                if not raw:
                    response = {"ok": False, "error": "Requête vide"}
                else:
                    try:
                        payload = json.loads(raw.splitlines()[0])
                    except ValueError:
                        payload = None
                        response = {"ok": False, "error": "JSON invalide"}
                    if isinstance(payload, dict):
                        response = self.handle(payload, peer_uid)
                    elif payload is not None:
                        response = {"ok": False, "error": "Requête invalide"}
            except Exception as exc:
                response = {"ok": False, "error": f"Connexion invalide : {exc}"}
            with contextlib.suppress(OSError):
                conn.sendall((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))

    def serve(self) -> None:
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists() or self.socket_path.is_symlink():
            self.socket_path.unlink()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server = server
        server.bind(str(self.socket_path))
        os.chmod(self.socket_path, 0o666)  # l'autorisation réelle est SO_PEERCRED + owner UID
        server.listen(16)
        server.settimeout(1.0)
        print(f"polydroid-helper: écoute sur {self.socket_path} (propriétaire UID {self.owner_uid()})", flush=True)
        try:
            while not self._stop.is_set():
                try:
                    conn, _ = server.accept()
                except socket.timeout:
                    continue
                except OSError:
                    if self._stop.is_set():
                        break
                    raise
                threading.Thread(target=self._serve_client, args=(conn,), daemon=True).start()
        finally:
            with contextlib.suppress(OSError):
                server.close()
            with contextlib.suppress(OSError):
                self.socket_path.unlink()

    def stop(self, *_args: Any) -> None:
        self._stop.set()
        if self._server is not None:
            with contextlib.suppress(OSError):
                self._server.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Assistant privilégié PolyDroid")
    parser.add_argument("--socket", default=DEFAULT_SOCKET)
    parser.add_argument("--waydroid-dir", default=DEFAULT_WAYDROID_DIR)
    parser.add_argument("--state-dir", default=DEFAULT_STATE_DIR)
    parser.add_argument("--owner-file", default=DEFAULT_OWNER_FILE)
    parser.add_argument("--lxc-info", default=DEFAULT_LXC_INFO)
    parser.add_argument("--skip-lxc-check", action="store_true", help="Réservé aux tests")
    args = parser.parse_args(argv)
    daemon = HelperDaemon(
        socket_path=args.socket,
        waydroid_dir=args.waydroid_dir,
        state_dir=args.state_dir,
        owner_file=args.owner_file,
        lxc_info_bin=args.lxc_info,
        skip_lxc_check=args.skip_lxc_check,
    )
    signal.signal(signal.SIGTERM, daemon.stop)
    signal.signal(signal.SIGINT, daemon.stop)
    try:
        daemon.serve()
    except OSError as exc:
        print(f"polydroid-helper: erreur fatale : {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
