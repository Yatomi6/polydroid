"""Private, idle-expiring pkexec worker. Only fixed Waydroid controls."""

import contextlib
import io
import json
import os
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


def serve(boot, limits):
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
