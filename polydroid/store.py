"""Signed F-Droid v2, APK inspection and local split archives."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path
from . import library, studio
from .studio import ROOT, require, adb_run
from .util import atomic_write_json, ensure_private_dir, read_json

OFFICIAL = {
    "url": "https://f-droid.org/repo",
    "fingerprint": "43238d512c1e5eb2d6569f4a3afbf5523418b82e0a3ed1552770abb9a9c9ccab",
}
SYNC = threading.Lock()
ANALYZER = ROOT / "tools/analysis/bin/python"


def vault(e):
    return ensure_private_dir(e.home / "apk-vault")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def download(url, dest, limit, expected=None):
    require(
        url.startswith("https://") and not re.search(r"[\s\\]", url),
        "URL HTTPS attendue",
    )
    result = subprocess.run(
        [
            "curl",
            "-q",
            "-fsSL",
            "--proto",
            "=https",
            "--max-time",
            "240",
            "--max-filesize",
            str(limit),
            "-o",
            str(dest),
            url,
        ],
        capture_output=True,
        timeout=250,
    )
    require(
        not result.returncode,
        "Téléchargement impossible. Vérifiez le réseau et le dépôt.",
    )
    if expected:
        require(
            digest(dest) == expected,
            "Empreinte SHA-256 incorrecte. Actualisez le dépôt.",
        )


def repo(e):
    return read_json(e.home / "repository.json", OFFICIAL)


def repo_path(e, source):
    return e.home / (
        "fdroid-" + library.key(source["url"] + source["fingerprint"]) + ".json"
    )


def local(value, fallback=""):
    if isinstance(value, str):
        return value
    if not value:
        return fallback
    return (
        value.get("fr-FR")
        or value.get("fr")
        or value.get("en-US")
        or next(iter(value.values()), fallback)
    )


def sync(e, source):
    url = source["url"].rstrip("/")
    fp = source["fingerprint"].replace(":", "").lower()
    require(
        re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::\d+)?(?:/[\w./-]+)?", url)
        and re.fullmatch("[a-f0-9]{64}", fp),
        "Adresse ou empreinte du dépôt incorrecte.",
    )
    source = {"url": url, "fingerprint": fp}
    path = repo_path(e, source)
    with SYNC, tempfile.TemporaryDirectory(dir=e.home) as d:
        jar = Path(d) / "entry.jar"
        index = Path(d) / "index.json"
        download(url + "/entry.jar", jar, 2000000)
        data = subprocess.run(
            ["java", str(ROOT / "scripts/VerifyIndex.java"), str(jar), fp],
            capture_output=True,
            timeout=25,
        )
        require(not data.returncode, "Signature de dépôt non reconnue. JDK 17+ requis.")
        signed = json.loads(data.stdout)
        old = read_json(path, {})
        require(
            signed["timestamp"] >= old.get("timestamp", 0),
            "Index antérieur à la copie locale.",
        )
        if signed["timestamp"] != old.get("timestamp"):
            info = signed["index"]
            require(
                info["name"] == "/index-v2.json" and info["sha256"], "Index v2 absent."
            )
            download(url + info["name"], index, 250000000, info["sha256"])
            packages = json.loads(index.read_bytes())["packages"]
            results = []
            for pkg, row in packages.items():
                m = row["metadata"]
                versions = []
                for v in row["versions"].values():
                    f = v["file"]
                    manifest = v["manifest"]
                    if not f["name"].endswith(".apk"):
                        continue
                    versions.append(
                        dict(
                            name=f["name"],
                            sha=f["sha256"],
                            size=f["size"],
                            code=manifest.get("versionCode", 0),
                            version=manifest.get("versionName", ""),
                            abi=manifest.get("nativecode", []),
                            sdk=manifest.get("usesSdk", {}).get("minSdkVersion", 1),
                        )
                    )
                if versions:
                    results.append(
                        dict(
                            package=pkg,
                            name=local(m.get("name"), pkg),
                            summary=local(m.get("summary")),
                            categories=m.get("categories", []),
                            versions=sorted(
                                versions, key=lambda v: v["code"], reverse=True
                            ),
                        )
                    )
            atomic_write_json(path, {"timestamp": signed["timestamp"], "apps": results})
        atomic_write_json(e.home / "repository.json", source)
    return {"ready": True}


def search(e, b):
    src = repo(e)
    data = read_json(repo_path(e, src), {})
    apps = data.get("apps", [])
    terms = str(b.get("query", "")).lower().split()
    cat = b.get("category")
    found = [
        a
        for a in apps
        if (not cat or cat in a["categories"])
        and all(
            t in (a["name"] + " " + a["package"] + " " + a["summary"]).lower()
            for t in terms
        )
    ]
    page = max(0, int(b.get("page", 0)))
    return dict(
        source=src,
        timestamp=data.get("timestamp"),
        categories=sorted({x for a in apps for x in a["categories"]}),
        total=len(found),
        items=found[page * 24 : (page + 1) * 24],
    )


def fetch(e, b):
    src = repo(e)
    v = next(
        (
            v
            for a in read_json(repo_path(e, src), {}).get("apps", [])
            if a["package"] == b["package"]
            for v in a["versions"]
            if v["sha"] == b["sha"]
        ),
        None,
    )
    require(
        v
        and re.fullmatch(r"/[\w.+-]+\.apk", v["name"])
        and re.fullmatch("[a-f0-9]{64}", v["sha"]),
        "Version indisponible.",
    )
    dest = vault(e) / (v["name"][1:-4] + "-" + v["sha"][:10] + ".apk")
    if not dest.exists() or digest(dest) != v["sha"]:
        with tempfile.TemporaryDirectory(dir=e.home) as d:
            tmp = Path(d) / "file.apk"
            download(src["url"] + v["name"], tmp, 2 * 1024**3, v["sha"])
            tmp.replace(dest)
    return next(
        f
        for f in library.scan(e)["files"]
        if f["name"] == dest.name and f["folder"] == library.key(dest.parent)
    )


def source_file(e, identifier):
    allfiles = library.scan(e)
    f = next((f for f in allfiles["files"] if f["id"] == identifier), None)
    require(f, "Fichier absent ou modifié. Actualisez.")
    path = (
        Path(next(d["path"] for d in allfiles["folders"] if d["id"] == f["folder"]))
        / f["name"]
    )
    require(path.is_file() and not path.is_symlink(), "Fichier non disponible.")
    return path


def bundle(z):
    members = [
        m
        for m in z.infolist()
        if m.filename.lower().endswith((".apk", ".obb")) and not m.is_dir()
    ]
    require(
        len(members) <= 300
        and sum(m.file_size for m in members) <= 6 * 1024**3
        and len(set(m.filename for m in members)) == len(members),
        "Archive vide, ambiguë ou volumineuse.",
    )
    require(
        any(m.filename.endswith(".apk") for m in members),
        "Aucun APK lisible. Les APKM chiffrés sont incompatibles.",
    )
    require(
        not any(m.flag_bits & 1 for m in members),
        "Archive chiffrée non prise en charge.",
    )
    return members


def inspect(e, identifier):
    file = source_file(e, identifier)
    cache = ensure_private_dir(e.home / "analysis") / (identifier + ".json")
    if cache.exists() and "xposed" in (stored := read_json(cache, {})):
        return stored
    result = dict(sha=digest(file), parts=[], name=file.name)
    with tempfile.TemporaryDirectory(dir=e.home) as d:
        if file.suffix.lower() != ".apk":
            with zipfile.ZipFile(file) as z:
                members = bundle(z)
                result["parts"] = [m.filename for m in members]
                base = min(
                    (m for m in members if m.filename.endswith(".apk")),
                    key=lambda m: (
                        Path(m.filename).name not in ("base.apk", "base-master.apk"),
                        len(m.filename),
                    ),
                )
                file = Path(d) / "base.apk"
                with z.open(base) as part, file.open("wb") as out:
                    shutil.copyfileobj(part, out)
        require(
            ANALYZER.exists(),
            "Exécutez scripts/install-analysis.sh pour activer cette fonction.",
        )
        proc = subprocess.run(
            [str(ANALYZER), str(ROOT / "scripts/analyze.py"), str(file)],
            env={**os.environ, "OPENBLAS_NUM_THREADS": "1"},
            capture_output=True,
            timeout=55,
        )
        if proc.returncode:
            require(result["parts"], "Manifeste non analysable.")
            return result
        result.update(json.loads(proc.stdout))
    atomic_write_json(cache, result)
    return result


def inventory(e):
    data = library.scan(e)
    src = repo(e)
    online = {
        a["package"]: a["versions"][0]["code"]
        for a in read_json(repo_path(e, src), {}).get("apps", [])
    }
    hashes = {}
    versions = {}
    for f in data["files"]:
        meta = read_json(e.home / "analysis" / (f["id"] + ".json"), {})
        f.update({**meta, "appName": meta.get("name"), "name": f["name"]})
        if "sha" in meta:
            f["duplicate"] = hashes.setdefault(f["sha"], f["id"]) != f["id"]
        if "package" in meta:
            pkg = f["package"]
            code = int(f.get("code") or 0)
            versions[pkg] = max(versions.get(pkg, 0), code)
            f["update"] = online.get(pkg, 0) > code
    for f in data["files"]:
        f["older"] = versions.get(f.get("package"), 0) > int(f.get("code") or 0)
    return data


def archive_install(e, i, b):
    path = source_file(e, b["file"])
    choice = b.get("parts", [])
    require(choice, "Sélectionnez le paquet de base et ses extensions.")
    with (
        e._exclusive("archive"),
        tempfile.TemporaryDirectory(dir=e.home) as d,
        zipfile.ZipFile(path) as z,
    ):
        e.ensure_apps_running(i)
        check = studio.session_guard(e, i)
        check()
        prefix = studio.connect(e)
        apks = []
        obbs = []
        for n, m in enumerate(bundle(z)):
            if m.filename not in choice:
                continue
            localpath = Path(d) / f"{n}{Path(m.filename).suffix}"
            with z.open(m) as part, localpath.open("wb") as f:
                shutil.copyfileobj(part, f)
            if m.filename.endswith(".apk"):
                apks.append(str(localpath))
            else:
                name = Path(m.filename).name
                match = re.fullmatch(
                    r"(?:main|patch)\.\d+\.([a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+)\.obb",
                    name,
                )
                require(match, "Nom OBB non conforme.")
                obbs.append((localpath, match[1], name))
        require(apks, "APK de base requis.")
        check()
        output = adb_run(
            prefix,
            "install-multiple" if len(apks) > 1 else "install",
            "-r",
            *apks,
            timeout=420,
        )
        require(b"Success" in output, "Installation refusée par Android.")
        for part, pkg, name in obbs:
            check()
            dest = "/sdcard/Android/obb/" + pkg
            adb_run(prefix, "shell", "mkdir", "-p", dest)
            adb_run(prefix, "push", str(part), dest + "/" + name, timeout=420)
        return {"apks": len(apks), "obb": len(obbs)}
