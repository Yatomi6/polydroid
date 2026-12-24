"""Accès au runtime Waydroid officiel installé sur la machine.

PolyDroid n'appelle que les commandes publiques de Waydroid. Le dossier /data
d'une instance est choisi en lançant la session avec XDG_DATA_HOME pointant
vers le dossier de l'instance : Waydroid monte alors
`$XDG_DATA_HOME/waydroid/data` sur /data dans son conteneur LXC.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any


class WaydroidRuntime:
    def __init__(
        self,
        bin_path: str | None = None,
        workdir: str | Path | None = None,
        start_timeout: float | None = None,
    ):
        self._explicit_bin = bin_path
        self.workdir = Path(
            workdir
            or os.environ.get("POLYDROID_WAYDROID_WORKDIR")
            or "/var/lib/waydroid"
        )
        if start_timeout is not None:
            self.start_timeout = float(start_timeout)
        else:
            self.start_timeout = float(os.environ.get("POLYDROID_START_TIMEOUT", "75"))

    @property
    def binary(self) -> str | None:
        if self._explicit_bin:
            return self._explicit_bin
        env = os.environ.get("POLYDROID_WAYDROID_BIN")
        if env:
            return env
        return shutil.which("waydroid") or (("/usr/bin/waydroid") if os.path.exists("/usr/bin/waydroid") else None)

    def _env(self, xdg_data_home: str | Path | None = None) -> dict[str, str]:
        env = os.environ.copy()
        if xdg_data_home is not None:
            env["XDG_DATA_HOME"] = str(xdg_data_home)
            for name in ("CONFIG", "STATE", "CACHE"):
                env[f"XDG_{name}_HOME"] = str(Path(xdg_data_home) / (".xdg-" + name.lower()))
        return env

    def run(
        self,
        args: list[str],
        *,
        xdg_data_home: str | Path | None = None,
        timeout: float = 30.0,
    ) -> subprocess.CompletedProcess[str]:
        binary = self.binary
        if not binary:
            raise RuntimeError("Waydroid n'est pas installé")
        return subprocess.run(
            [binary, *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=self._env(xdg_data_home),
            check=False,
        )

    def version(self) -> str | None:
        try:
            proc = self.run(["--version"], timeout=6)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return None
        text = (proc.stdout or proc.stderr or "").strip()
        match = re.search(r"(\d+\.\d+(?:\.\d+)?)", text)
        return match.group(1) if match else (text.splitlines()[-1] if text else None)

    def initialized(self) -> bool:
        if os.environ.get("POLYDROID_FORCE_INITIALIZED") == "1":
            return True
        images = self.workdir / "images"
        return (
            (images / "system.img").is_file()
            and (images / "vendor.img").is_file()
            and (self.workdir / "waydroid.cfg").is_file()
        )

    def image_label(self) -> str:
        """Description lisible de l'image partagée, déduite de waydroid.cfg."""
        cfg = self.workdir / "waydroid.cfg"
        try:
            text = cfg.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return "Image Waydroid partagée"
        label = "Waydroid"
        if "lineage" in text.lower():
            label = "LineageOS"
        if "GAPPS" in text:
            label += " · GAPPS"
        elif "FOSS" in text:
            label += " · FOSS"
        elif "VANILLA" in text:
            label += " · Vanilla"
        return label

    @staticmethod
    def parse_status(text: str) -> dict[str, str]:
        parsed: dict[str, str] = {}
        for line in text.splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            parsed[key.strip().lower().replace(" ", "_")] = value.strip()
        return parsed

    def status(self) -> dict[str, Any]:
        try:
            proc = self.run(["status"], timeout=8)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            return {"available": False, "session": "STOPPED", "container": "STOPPED",
                    "running": False, "raw": "", "error": str(exc)}
        raw = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        parsed = self.parse_status(proc.stdout or "")
        session = parsed.get("session", "STOPPED").upper()
        container = parsed.get("container", "STOPPED").upper()
        return {
            "available": proc.returncode == 0,
            "session": session,
            "container": container,
            "running": session == "RUNNING",
            "ip": parsed.get("ip_address"),
            "session_user": parsed.get("session_user"),
            "vendor_type": parsed.get("vendor_type"),
            "raw": raw,
            "error": None if proc.returncode == 0 else (proc.stderr or proc.stdout or "").strip(),
        }

    def start_session_process(self, xdg_data_home: Path, log_path: Path, clipboard=False) -> subprocess.Popen[bytes]:
        binary = self.binary
        if not binary:
            raise RuntimeError("Waydroid n'est pas installé")
        log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(log_path, "ab") as log_file:
            log_file.write(
                f"\n--- PolyDroid : démarrage de session {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode()
            )
            log_file.flush()
            proc = subprocess.Popen(
                [binary, "session", "start"],
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                env={**self._env(xdg_data_home),
                     "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "scripts/clipboard"),
                     "POLYDROID_CLIPBOARD": clipboard if isinstance(clipboard,str) else ("yes" if clipboard else "no")},
                start_new_session=True,
                close_fds=True,
            )
        return proc

    def wait_until_running(self, timeout: float | None = None) -> dict[str, Any] | None:
        deadline = time.monotonic() + (timeout if timeout is not None else self.start_timeout)
        last: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            last = self.status()
            if last.get("running") and last.get("container", "").upper() in ("RUNNING", "FROZEN"):
                return last
            time.sleep(0.35)
        return None if not (last and last.get("running") and last.get("container", "").upper() in ("RUNNING", "FROZEN")) else last

    def wait_until_stopped(self, timeout: float = 25.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.status().get("running"):
                return True
            time.sleep(0.35)
        return not self.status().get("running")

    def stop_session(self, xdg_data_home: str | Path | None = None, timeout: float = 25.0) -> subprocess.CompletedProcess[str] | None:
        try:
            return self.run(["session", "stop"], xdg_data_home=xdg_data_home, timeout=timeout)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return None

    def terminate_process(self, proc: subprocess.Popen[Any] | None, timeout: float = 8.0) -> None:
        if proc is None:
            return
        if proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            with_suppress(lambda: proc.terminate())
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            with_suppress(lambda: os.killpg(os.getpgid(proc.pid), signal.SIGKILL))
            with_suppress(lambda: proc.kill())
            with_suppress(lambda: proc.wait(timeout=3))

    def open_full_ui(self, xdg_data_home: Path, log_path: Path) -> subprocess.Popen[bytes]:
        binary = self.binary
        if not binary:
            raise RuntimeError("Waydroid n'est pas installé")
        log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(log_path, "ab") as log_file:
            log_file.write(
                f"\n--- PolyDroid : ouverture de l'écran Android {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n".encode()
            )
            log_file.flush()
            return subprocess.Popen(
                [binary, "show-full-ui"],
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                env=self._env(xdg_data_home),
                start_new_session=True,
                close_fds=True,
            )

    # ------------------------------------------------------------------ apps
    @staticmethod
    def parse_app_list(output: str) -> list[dict[str, Any]]:
        apps: list[dict[str, Any]] = []
        current: dict[str, Any] | None = None
        for raw_line in output.splitlines():
            line = raw_line.rstrip("\r")
            if line.startswith("Name: "):
                if current and current.get("package"):
                    apps.append(current)
                current = {"name": line[len("Name: "):].strip(), "package": "", "categories": []}
            elif line.startswith("packageName: ") and current is not None:
                current["package"] = line[len("packageName: "):].strip()
            elif line.startswith("\t") and current is not None:
                category = line.strip()
                if category:
                    current["categories"].append(category)
        if current and current.get("package"):
            apps.append(current)
        unique: dict[str, dict[str, Any]] = {}
        for app in apps:
            pkg = app["package"]
            if pkg and pkg not in unique:
                unique[pkg] = app
        return sorted(unique.values(), key=lambda item: (item["name"].lower(), item["package"]))

    def app_list(self, xdg_data_home: Path, timeout: float = 30.0) -> tuple[bool, list[dict[str, Any]], str]:
        try:
            proc = self.run(["app", "list"], xdg_data_home=xdg_data_home, timeout=timeout)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            return False, [], str(exc)
        apps = self.parse_app_list(proc.stdout or "")
        if proc.returncode != 0 and not apps:
            message = (proc.stderr or proc.stdout or "waydroid app list a échoué").strip()
            return False, [], message
        return True, apps, (proc.stderr or "").strip()

    def app_install(self, xdg_data_home: Path, apk_path: Path, timeout: float = 300.0) -> tuple[bool, str]:
        try:
            proc = self.run(["app", "install", str(apk_path)], xdg_data_home=xdg_data_home, timeout=timeout)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        message = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        return proc.returncode == 0, message

    def app_launch(self, xdg_data_home: Path, package: str, timeout: float = 30.0) -> tuple[bool, str]:
        try:
            proc = self.run(["app", "launch", package], xdg_data_home=xdg_data_home, timeout=timeout)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        return proc.returncode == 0, ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()

    def app_remove(self, xdg_data_home: Path, package: str, timeout: float = 60.0) -> tuple[bool, str]:
        try:
            proc = self.run(["app", "remove", package], xdg_data_home=xdg_data_home, timeout=timeout)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        return proc.returncode == 0, ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()


def with_suppress(func) -> None:
    try:
        func()
    except Exception:
        pass
