"""Adaptateur pour le mode Ne pas déranger (DND) d'Omarchy 4.x.

Omarchy 4.5 expose `omarchy-shell notifications isDnd` et
`omarchy-shell notifications setDnd true|false`. Les versions précédentes
n'avaient que `toggleDnd` : on garde un repli prudent.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Any


class OmarchyDND:
    def __init__(self, shell_bin: str | None = None, timeout: float = 4.0):
        self._explicit_bin = shell_bin
        self.timeout = timeout

    @property
    def binary(self) -> str | None:
        if self._explicit_bin:
            return self._explicit_bin
        env = os.environ.get("POLYDROID_OMARCHY_SHELL")
        if env:
            return env
        return shutil.which("omarchy-shell")

    def _run(self, *args: str) -> subprocess.CompletedProcess[str] | None:
        binary = self.binary
        if not binary or not os.path.exists(binary):
            return None
        try:
            return subprocess.run(
                [binary, *args],
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None

    @staticmethod
    def _parse_state(output: str) -> str | None:
        for line in reversed(output.splitlines()):
            cleaned = line.strip().lower()
            if cleaned in ("on", "off"):
                return cleaned
            match = re.fullmatch(r"(?:dnd(?:\s+is)?\s*[:=]?\s*)?(on|off)\.?", cleaned)
            if match:
                return match.group(1)
        return None

    def state(self) -> str:
        """Renvoie 'on', 'off' ou 'unknown'."""
        for method in ("isDnd", "dndState"):
            proc = self._run("notifications", method)
            if proc is None:
                return "unknown"
            if proc.returncode == 0:
                parsed = self._parse_state(proc.stdout or "")
                if parsed:
                    return parsed
        return "unknown"

    def set(self, enabled: bool) -> str | None:
        """Active/désactive le DND. Renvoie le nouvel état ou None si indisponible."""
        desired = "on" if enabled else "off"
        proc = self._run("notifications", "setDnd", "true" if enabled else "false")
        if proc is not None and proc.returncode == 0:
            parsed = self._parse_state(proc.stdout or "") or self.state()
            if parsed == desired:
                return parsed
        current = self.state()
        if current == desired:
            return current
        if current in ("on", "off"):
            toggled = self._run("notifications", "toggleDnd")
            if toggled is not None and toggled.returncode == 0:
                parsed = self._parse_state(toggled.stdout or "") or self.state()
                if parsed == desired:
                    return parsed
        return None

    def status(self) -> dict[str, Any]:
        binary = self.binary
        if not binary or not os.path.exists(binary):
            return {"available": False, "dnd": "unknown", "binary": None,
                    "error": "omarchy-shell introuvable"}
        state = self.state()
        return {
            "available": state in ("on", "off"),
            "dnd": state,
            "binary": binary,
            "error": None if state in ("on", "off") else "Le shell Omarchy ne répond pas",
        }
