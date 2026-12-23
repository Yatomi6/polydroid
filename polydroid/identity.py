"""Identité d'appareil par instance et rotation des identifiants Android.

Ce module ne dépend d'aucun privilège : il modifie uniquement des fichiers
situés dans le dossier /data de l'instance (appartenant à l'utilisateur).
Les identifiants réseau (MAC veth) et les propriétés d'appareil sont appliqués
par l'assistant privilégié au démarrage (voir helperd.py).
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
import secrets
import shutil
import sqlite3
import string
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

COLORS = ["violet", "cyan", "amber", "rose", "emerald", "orange"]

# Profils génériques : aucun modèle réel n'est usurpé.
PROFILES: list[dict[str, str]] = [
    {"brand": "Aurora", "manufacturer": "Aurora Labs", "model": "Aurora A1", "device": "aurora_a1", "product": "aurora_a1"},
    {"brand": "Nova", "manufacturer": "Nova Devices", "model": "Nova N5", "device": "nova_n5", "product": "nova_n5"},
    {"brand": "Lumen", "manufacturer": "Lumen Mobile", "model": "Lumen L7", "device": "lumen_l7", "product": "lumen_l7"},
    {"brand": "Kestrel", "manufacturer": "Kestrel Systems", "model": "Kestrel K3", "device": "kestrel_k3", "product": "kestrel_k3"},
    {"brand": "Vega", "manufacturer": "Vega Electronics", "model": "Vega V9", "device": "vega_v9", "product": "vega_v9"},
    {"brand": "Orbis", "manufacturer": "Orbis Technologies", "model": "Orbis O4", "device": "orbis_o4", "product": "orbis_o4"},
    {"brand": "Solace", "manufacturer": "Solace Mobile", "model": "Solace S2", "device": "solace_s2", "product": "solace_s2"},
    {"brand": "Arden", "manufacturer": "Arden Devices", "model": "Arden R6", "device": "arden_r6", "product": "arden_r6"},
]

SERIAL_ALPHABET = string.ascii_uppercase + string.digits
INSTANCE_ID_RE = r"^[0-9a-f]{8}$"
MAC_RE = r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$"


def _random_mac() -> str:
    """MAC locale et unicast (premier octet x2/x6/xA/xE), jamais globale."""
    first = (secrets.randbelow(128) & 0xFC) | 0x02
    octets = [first] + [secrets.randbelow(256) for _ in range(5)]
    return ":".join(f"{value:02x}" for value in octets)


def _unique_mac(existing: set[str]) -> str:
    for _ in range(100):
        mac = _random_mac()
        if mac not in existing:
            return mac
    raise RuntimeError("Impossible de générer une adresse MAC unique")


def generate_identity(existing_macs: set[str] | None = None) -> dict[str, str]:
    """Génère un profil d'appareil complet et cohérent pour une instance."""
    existing = {m.lower() for m in (existing_macs or set())}
    veth = _unique_mac(existing)
    existing.add(veth)
    wifi = _unique_mac(existing)
    existing.add(wifi)
    bt = _unique_mac(existing)
    profile = dict(secrets.choice(PROFILES))
    serial = "PD" + "".join(secrets.choice(SERIAL_ALPHABET) for _ in range(10))
    hostname = "android-" + secrets.token_hex(3)
    identity = {
        "seed": secrets.token_hex(32),  # 256 bits, sert à dériver les SSAID par application
        "veth_mac": veth,
        "wifi_mac": wifi,
        "bt_mac": bt,
        "serial": serial,
        "hostname": hostname,
    }
    identity.update(profile)
    return identity


def validate_identity(identity: dict[str, Any]) -> dict[str, str]:
    """Valide et normalise une identité (utilisé aussi par l'assistant)."""
    if not isinstance(identity, dict):
        raise ValueError("Identité invalide")
    keys = (
        "seed", "veth_mac", "wifi_mac", "bt_mac", "serial", "hostname",
        "brand", "manufacturer", "model", "device", "product",
    )
    missing = [key for key in keys if key not in identity]
    if missing:
        raise ValueError("Champs d'identité manquants : " + ", ".join(missing))
    result = {key: str(identity[key]) for key in keys}
    if len(result["seed"]) != 64:
        raise ValueError("Graine SSAID invalide")
    try:
        bytes.fromhex(result["seed"])
    except ValueError as exc:
        raise ValueError("Graine SSAID invalide") from exc
    for key in ("veth_mac", "wifi_mac", "bt_mac"):
        value = result[key].lower()
        import re

        if not re.fullmatch(MAC_RE, value):
            raise ValueError(f"Adresse MAC invalide : {key}")
        if (int(value[:2], 16) & 0x03) != 0x02:
            raise ValueError(f"L'adresse MAC {key} doit être locale et unicast")
        result[key] = value
    import re

    if not re.fullmatch(r"[A-Z0-9]{8,16}", result["serial"]):
        raise ValueError("Numéro de série invalide")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,30}", result["hostname"]):
        raise ValueError("Nom d'hôte invalide")
    for key in ("brand", "manufacturer", "model"):
        if not re.fullmatch(r"[A-Za-z0-9 _.-]{1,32}", result[key]):
            raise ValueError(f"Propriété {key} invalide")
    for key in ("device", "product"):
        if not re.fullmatch(r"[a-z0-9_]{1,32}", result[key]):
            raise ValueError(f"Propriété {key} invalide")
    return result


# ---------------------------------------------------------------------------
# Inspection des identifiants réellement présents dans /data
# ---------------------------------------------------------------------------

def _ssaid_files(data_dir: Path) -> list[Path]:
    root = data_dir / "system" / "users"
    if not root.is_dir():
        return []
    return sorted(root.glob("*/settings_ssaid.xml"))


def _gsf_databases(data_dir: Path) -> list[Path]:
    found: list[Path] = []
    for pattern in ("data/*/*/gservices.db", "user/*/*/gservices.db", "user_de/*/*/gservices.db"):
        for path in data_dir.glob(pattern):
            if path.is_file() and not path.is_symlink() and path not in found:
                found.append(path)
    return sorted(found)


def _read_gsf_id(db_path: Path) -> str | None:
    try:
        uri = f"file:{db_path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=1.5)
        try:
            row = conn.execute(
                "SELECT value FROM main WHERE name = 'android_id' LIMIT 1"
            ).fetchone()
            return str(row[0]) if row and row[0] is not None else None
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return None


def inspect_identity(data_dir: Path) -> dict[str, Any]:
    """Lit les identifiants effectivement stockés dans le /data de l'instance."""
    data_dir = Path(data_dir)
    result: dict[str, Any] = {
        "ssaid_present_files": 0,
        "ssaid_userkey": None,
        "ssaid_app_count": 0,
        "gsf_id": None,
        "has_android_data": False,
    }
    if not data_dir.is_dir():
        return result
    files = _ssaid_files(data_dir)
    for path in files:
        try:
            root = ET.parse(path).getroot()
        except (ET.ParseError, OSError):
            continue
        result["ssaid_present_files"] += 1
        result["has_android_data"] = True
        for setting in root.findall("setting"):
            package = setting.get("package", "")
            name = setting.get("name", "")
            if package == "android" and name == "userkey":
                if result["ssaid_userkey"] is None:
                    result["ssaid_userkey"] = setting.get("value")
            elif package and (name.isdigit() or setting.get("value")):
                result["ssaid_app_count"] += 1
    for db in _gsf_databases(data_dir):
        result["has_android_data"] = True
        gsf = _read_gsf_id(db)
        if gsf is not None:
            result["gsf_id"] = gsf
            break
    return result


# ---------------------------------------------------------------------------
# Rotation des identifiants stockés
# ---------------------------------------------------------------------------

def _derive_hex(seed: bytes, label: str, hex_chars: int) -> str:
    digest = hmac.new(seed, label.encode("utf-8"), hashlib.sha256).hexdigest().upper()
    return digest[:hex_chars]


def _new_gsf_id() -> str:
    """Identifiant GSF à 19 chiffres, comme celui généré par les services Google."""
    first = secrets.choice("123456789")
    rest = "".join(secrets.choice(string.digits) for _ in range(18))
    return first + rest


def _write_xml_atomic(path: Path, root: ET.Element) -> None:
    body = ET.tostring(root, encoding="unicode", short_empty_elements=True)
    text = "<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n" + body + "\n"
    mode = (path.stat().st_mode & 0o777) if path.exists() else 0o600
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.close(fd)
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def _rotate_ssaid_file(path: Path, data_dir: Path, seed: bytes) -> int:
    tree = ET.parse(path)
    root = tree.getroot()
    relative = path.relative_to(data_dir).as_posix()
    updated = 0
    for setting in root.findall("setting"):
        package = setting.get("package", "")
        name = setting.get("name", "")
        new_value: str | None = None
        if package == "android" and name == "userkey":
            new_value = hmac.new(seed, f"userkey:{relative}".encode("utf-8"), hashlib.sha256).hexdigest().upper()
            updated += 1
        elif package != "android" and name:
            new_value = _derive_hex(seed, f"ssaid:{relative}:{package}:{name}", 16)
            updated += 1
        if new_value is None:
            continue
        if "value" in setting.attrib:
            setting.set("value", new_value)
        if "defaultValue" in setting.attrib:
            setting.set("defaultValue", new_value)
    _write_xml_atomic(path, root)
    return updated


def _rotate_gsf_database(path: Path, new_gsf_id: str) -> bool:
    conn = sqlite3.connect(str(path), timeout=3.0)
    try:
        conn.execute("PRAGMA busy_timeout = 3000")
        table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='main'"
        ).fetchone()
        if not table:
            return False
        cursor = conn.execute(
            "UPDATE main SET value = ? WHERE name = 'android_id'", (new_gsf_id,)
        )
        changed = cursor.rowcount > 0
        conn.commit()
        return changed
    finally:
        conn.close()


def rotate_data_identity(data_dir: Path, seed_hex: str, gsf_id: str | None = None) -> dict[str, Any]:
    """Pivote les identifiants Android présents dans /data (instance arrêtée).

    - settings_ssaid.xml : userkey (64 hex) + un SSAID de 16 hex par application.
    - gservices.db : GSF ID à 19 chiffres.
    Si aucun fichier n'existe (premier démarrage), rien n'est inventé : Android
    générera des valeurs aléatoires propres à ce /data.
    """
    data_dir = Path(data_dir)
    seed = bytes.fromhex(seed_hex)
    gsf = gsf_id or _new_gsf_id()
    report: dict[str, Any] = {
        "ssaid_files": 0,
        "ssaid_rows": 0,
        "gsf_databases": 0,
        "gsf_updated": False,
        "warnings": [],
    }
    for path in _ssaid_files(data_dir):
        try:
            report["ssaid_rows"] += _rotate_ssaid_file(path, data_dir, seed)
            report["ssaid_files"] += 1
        except (OSError, ET.ParseError, ValueError) as exc:
            report["warnings"].append(f"SSAID non modifié ({path.name}) : {exc}")
    for db in _gsf_databases(data_dir):
        report["gsf_databases"] += 1
        try:
            if _rotate_gsf_database(db, gsf):
                report["gsf_updated"] = True
        except (sqlite3.Error, OSError) as exc:
            report["warnings"].append(f"GSF ID non modifié ({db.parent.name}) : {exc}")
    return report


def identity_for_display(identity: dict[str, Any], live: dict[str, Any] | None = None) -> dict[str, Any]:
    """Vue sans secret de l'identité, destinée à l'interface."""
    result = {
        "brand": identity.get("brand"),
        "manufacturer": identity.get("manufacturer"),
        "model": identity.get("model"),
        "device": identity.get("device"),
        "product": identity.get("product"),
        "serial": identity.get("serial"),
        "hostname": identity.get("hostname"),
        "veth_mac": identity.get("veth_mac"),
        "wifi_mac": identity.get("wifi_mac"),
        "bt_mac": identity.get("bt_mac"),
    }
    if live:
        result.update({
            "ssaid_userkey": live.get("ssaid_userkey"),
            "ssaid_app_count": live.get("ssaid_app_count", 0),
            "ssaid_present": bool(live.get("ssaid_present_files")),
            "gsf_id": live.get("gsf_id"),
            "gsf_present": bool(live.get("gsf_id")),
            "has_android_data": bool(live.get("has_android_data")),
        })
    return result


def copy_file_preserve(src: Path, dst: Path) -> None:
    shutil.copy2(src, dst)
