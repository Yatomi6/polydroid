"""One private two-way pipe per UI server. Never store credentials."""

import atexit
import contextlib
import json
from pathlib import Path
import select
import subprocess
import threading
import time

WORKER = Path(__file__).resolve().parents[1] / "scripts/session_admin.py"


class Admin:
    def __init__(self):
        self.lock = threading.RLock()
        self.process = None
        self.last = 0

    def active(self):
        p = self.process
        return (
            p is not None and p.poll() is None and time.monotonic() - self.last < 1795
        )

    def close(self):
        with self.lock:
            p, self.process = self.process, None
            if p is not None:
                with contextlib.suppress(OSError):
                    p.stdin.close()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    threading.Thread(target=p.wait, daemon=True).start()
                p.stdout.close()

    def _read(self, timeout):
        p = self.process
        if not select.select([p.stdout], [], [], timeout)[0]:
            raise RuntimeError("Délai de l’autorisation PolyDroid dépassé.")
        line = p.stdout.readline()
        if not line:
            raise RuntimeError("Autorisation annulée ou expirée.")
        data = json.loads(line)
        if data.get("error"):
            raise RuntimeError(data["error"])
        self.last = time.monotonic()
        return data

    def _send(self, data, timeout):
        line = json.dumps(data) + "\n"
        if len(line) > 65536:
            raise ValueError("Paramètres trop volumineux.")
        self.process.stdin.write(line)
        self.process.stdin.flush()
        return self._read(timeout)

    @contextlib.contextmanager
    def request(self, operation, profile):
        with self.lock:
            try:
                if not self.active():
                    self.close()
                    self.process = subprocess.Popen(
                        [
                            "/usr/bin/pkexec",
                            "--disable-internal-agent",
                            "/usr/bin/python3",
                            "-I",
                            str(WORKER),
                        ],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        text=True,
                    )
                    if not self._read(180).get("ready"):
                        raise RuntimeError("Initialisation impossible.")
                result = self._send(
                    dict(operation=operation, profile=profile),
                    900 if operation == "boot" else 160,
                )
                if operation == "boot":
                    if not result.get("mounted"):
                        raise RuntimeError("Montage indisponible.")
                    try:
                        yield result
                    finally:
                        if not self._send({"release": True}, 15).get("done"):
                            raise RuntimeError("Restauration du profil incomplète.")
                else:
                    yield result
            except BaseException:
                self.close()
                raise


session = Admin()
atexit.register(session.close)
