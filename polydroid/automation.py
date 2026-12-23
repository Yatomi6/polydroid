"""Visual conditions, relative coordinates, debugging and run reporting."""

from .studio import require, number, adb_run, ROOT
from .util import atomic_write_json
import base64, subprocess, re, time
import xml.etree.ElementTree as ET
import json

ADVANCED = (
    "pixel",
    "ocr",
    "element",
    "clickText",
    "match",
    "launch",
    "focus",
    "text",
    "breakpoint",
    "jump",
)


def validate(step):
    kind = step["type"]
    if kind == "pixel":
        number(step.get("x"))
        number(step.get("y"))
        require(
            re.fullmatch("#[0-9a-fA-F]{6}", step.get("value", "")),
            "Couleur attendue au format #RRGGBB.",
        )
    elif kind == "jump":
        number(step.get("target"), 1, 500)
    elif kind == "match":
        require(
            isinstance(step.get("value"), str) and 0 < len(step["value"]) <= 200000,
            "Modèle visuel manquant ou trop grand.",
        )
    elif kind != "breakpoint":
        value = step.get("value", "")
        require(
            isinstance(value, str) and 0 < len(value) <= 200,
            "Indiquez une valeur pour cette action.",
        )
        if kind in ("launch", "focus"):
            require(
                re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+", value),
                "Paquet attendu.",
            )
        if kind == "text":
            require(
                re.fullmatch(r"[a-zA-Z0-9 .,/_@+-]+", value),
                "La saisie ADB accepte ici les caractères latins simples.",
            )
    if kind in ("pixel", "ocr", "element", "clickText", "match"):
        number(step.get("ms"), 100, 600000)
        number(step.get("otherwise", 0), 0, 500)
    return step


def screenshot(p):
    data = adb_run(p, "exec-out", "screencap", "-p")
    require(data.startswith(b"\x89PNG"), "Capture impossible")
    return data


def find(p, s):
    value = s["value"]
    kind = s["type"]
    if kind in ("element", "clickText"):
        xml = adb_run(p, "exec-out", "uiautomator dump /dev/tty").decode(
            errors="replace"
        )
        if "<hierarchy" not in xml or "</hierarchy>" not in xml:
            return False
        for node in ET.fromstring(
            xml[xml.index("<hierarchy") : xml.index("</hierarchy>") + 12]
        ).iter("node"):
            if any(
                value.casefold() in node.get(k, "").casefold()
                for k in ("text", "resource-id", "content-desc")
            ):
                if kind == "clickText":
                    bounds = list(
                        map(int, re.findall("[0-9]+", node.get("bounds", "")))
                    )
                    if len(bounds) != 4:
                        continue
                    adb_run(
                        p,
                        "shell",
                        "input",
                        "tap",
                        str((bounds[0] + bounds[2]) // 2),
                        str((bounds[1] + bounds[3]) // 2),
                    )
                return True
        return False
    data = screenshot(p)
    if kind == "ocr":
        proc = subprocess.run(
            ["tesseract", "stdin", "stdout"],
            input=data,
            capture_output=True,
            timeout=12,
        )
        require(
            not proc.returncode,
            "OCR indisponible. Installez Tesseract et les données de langue.",
        )
        return value.casefold() in proc.stdout.decode(errors="replace").casefold()
    py = ROOT / "tools/analysis/bin/python"
    require(py.is_file(), "Installez les outils d’analyse.")
    out = subprocess.run(
        [str(py), str(ROOT / "scripts/vision.py")],
        input=json.dumps(
            dict(
                image=base64.b64encode(data).decode(),
                kind=kind,
                value=value,
                x=s.get("x"),
                y=s.get("y"),
            )
        ).encode(),
        capture_output=True,
        timeout=12,
    )
    require(not out.returncode, "Image illisible ou coordonnées hors limites.")
    result = json.loads(out.stdout)
    if kind == "match" and result:
        adb_run(p, "shell", "input", "tap", str(result[0]), str(result[1]))
    return bool(result)


def sequence(e, i, p, m, cancel, check, command, start=0, single=False):
    import shlex
    from .studio import adb_run

    steps = m["steps"]
    began = time.monotonic()
    n = 0
    cursor = start
    status = {"state": "running", "total": len(steps), "step": 0}
    dest = e._inst_dir(i) / "run.json"

    def publish(state, **kw):
        status.update(state=state, elapsed=round(time.monotonic() - began, 2), **kw)
        atomic_write_json(dest, status)

    scale = (1, 1)
    try:
        if m.get("relative") and m.get("reference"):
            data = screenshot(p)
            scale = tuple(
                int.from_bytes(data[16 + j * 4 : 20 + j * 4], "big") / max(1, v)
                for j, v in enumerate(m["reference"])
            )
        for repeat in range(1 if single else m["repeat"]):
            while cursor < len(steps):
                if cancel.is_set():
                    publish("cancelled")
                    return {"stopped": True}
                n += 1
                require(
                    n <= 500000 and time.monotonic() - began < 86400,
                    "Limite de sécurité de lecture atteinte.",
                )
                step = dict(steps[cursor])
                kind = step["type"]
                publish("running", step=cursor + 1, repeat=repeat + 1, kind=kind)
                for k in ("x", "y", "x2", "y2"):
                    if k in step:
                        step[k] = round(step[k] * scale[int(k.startswith("y"))])
                cursor += 1
                check()
                if kind == "breakpoint":
                    publish("paused", resume=cursor)
                    return {"paused": True, "resume": cursor}
                elif kind == "jump":
                    cursor = step["target"] - 1
                    cancel.wait(0.05)
                elif kind == "launch":
                    adb_run(
                        p,
                        "shell",
                        "monkey",
                        "-p",
                        step["value"],
                        "-c",
                        "android.intent.category.LAUNCHER",
                        "1",
                    )
                elif kind == "focus":
                    out = adb_run(p, "shell", "dumpsys", "window", "windows").decode(
                        errors="replace"
                    )
                    require(
                        any(
                            step["value"] + "/" in l and "mCurrentFocus" in l
                            for l in out.splitlines()
                        ),
                        "Application attendue hors focus.",
                    )
                elif kind == "text":
                    adb_run(
                        p,
                        "shell",
                        "input text " + shlex.quote(step["value"].replace(" ", "%s")),
                    )
                elif kind in ADVANCED:
                    end = time.monotonic() + step["ms"] / 1000
                    while not cancel.is_set():
                        check()
                        if find(p, step):
                            break
                        if time.monotonic() >= end:
                            require(
                                step.get("otherwise", 0) > 0,
                                "Condition non satisfaite avant expiration.",
                            )
                            cursor = step["otherwise"] - 1
                            break
                        cancel.wait(0.25)
                else:
                    action = command(step)
                    if isinstance(action, float):
                        cancel.wait(action)
                    else:
                        adb_run(p, "shell", *action)
                if single:
                    break
            if not single:
                cursor = 0
        publish("cancelled" if cancel.is_set() else "done")
        return {"stopped": cancel.is_set(), "resume": cursor if single else 0}
    except Exception as exc:
        publish("error", error=str(exc)[:240])
        raise
