"""Helper in the optional analysis venv. Never executes Android code."""

import base64, hashlib, io, json, sys, zipfile, resource

resource.setrlimit(resource.RLIMIT_AS, (3100 * 1024**2, 3100 * 1024**2))
from loguru import logger

logger.remove()
from androguard.core.apk import APK
from PIL import Image


def inspect(path):
    apk = APK(path)
    if not apk.is_valid_APK():
        raise ValueError("Manifeste APK illisible")
    out = dict(
        package=apk.get_package(),
        name=apk.get_app_name(),
        version=apk.get_androidversion_name(),
        code=apk.get_androidversion_code(),
        sdk=apk.get_min_sdk_version(),
        permissions=sorted(set(apk.get_permissions())),
        abi=sorted(
            {
                p.split("/")[1]
                for p in apk.get_files()
                if p.startswith("lib/") and p.endswith(".so")
            }
        ),
        icon="",
        signers=[],
    )
    out["xposed"] = bool(
        {
            "assets/xposed_init",
            "META-INF/xposed/java_init.list",
            "META-INF/xposed/native_init.list",
        }.intersection(apk.get_files())
    )
    try:
        out["signers"] = [
            hashlib.sha256(c.dump()).hexdigest() for c in apk.get_certificates()
        ]
    except Exception:
        pass
    try:
        with zipfile.ZipFile(path) as z:
            candidates = [apk.get_app_icon()] + [
                p for p in z.namelist() if "ic_launcher" in p
            ]
            for file in candidates:
                if (
                    not file
                    or not file.endswith((".png", ".webp", ".jpg"))
                    or z.getinfo(file).file_size > 4 * 1024**2
                ):
                    continue
                with Image.open(io.BytesIO(z.read(file))) as im:
                    im.thumbnail((88, 88))
                    buf = io.BytesIO()
                    im.save(buf, "PNG")
                    out["icon"] = base64.b64encode(buf.getvalue()).decode()
                    break
    except Exception:
        pass
    return out


if __name__ == "__main__":
    print(json.dumps(inspect(sys.argv[1])))
