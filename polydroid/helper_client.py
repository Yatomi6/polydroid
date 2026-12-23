"""Client du petit assistant privilégié PolyDroid (socket Unix locale)."""

from __future__ import annotations

import json
import os
import socket
from typing import Any


class HelperUnavailable(RuntimeError):
    """L'assistant privilégié n'est pas installé ou n'est pas joignable."""


class HelperError(RuntimeError):
    """L'assistant est joignable mais a refusé ou échoué."""


class HelperClient:
    def __init__(self, socket_path: str | None = None, timeout: float = 8.0):
        self.socket_path = socket_path or os.environ.get("POLYDROID_HELPER_SOCKET") or "/run/polydroid/helper.sock"
        self.timeout = timeout

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            try:
                sock.connect(self.socket_path)
            except OSError as exc:
                raise HelperUnavailable(f"Assistant privilégié injoignable ({exc.strerror or exc})") from exc
            body = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
            try:
                sock.sendall(body)
                sock.shutdown(socket.SHUT_WR)
            except OSError as exc:
                raise HelperUnavailable(f"Communication impossible avec l'assistant ({exc})") from exc
            chunks: list[bytes] = []
            total = 0
            while True:
                try:
                    chunk = sock.recv(65536)
                except socket.timeout as exc:
                    raise HelperUnavailable("L'assistant privilégié ne répond pas") from exc
                if not chunk:
                    break
                total += len(chunk)
                if total > 262144:
                    raise HelperError("Réponse de l'assistant trop volumineuse")
                chunks.append(chunk)
            raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
            if not raw:
                raise HelperUnavailable("Réponse vide de l'assistant")
            try:
                data = json.loads(raw)
            except ValueError as exc:
                raise HelperError("Réponse illisible de l'assistant") from exc
            if not isinstance(data, dict):
                raise HelperError("Réponse invalide de l'assistant")
            return data
        finally:
            sock.close()

    def ping(self) -> dict[str, Any]:
        response = self._request({"action": "ping"})
        if not response.get("ok"):
            raise HelperUnavailable(response.get("error") or "Assistant indisponible")
        return response

    def is_available(self) -> bool:
        if not os.path.exists(self.socket_path):
            return False
        try:
            self.ping()
            return True
        except (HelperUnavailable, HelperError):
            return False

    def status(self) -> dict[str, Any]:
        try:
            response = self._request({"action": "status"})
        except HelperUnavailable as exc:
            return {"available": False, "reason": str(exc), "applied_instance": None}
        except HelperError as exc:
            return {"available": False, "reason": str(exc), "applied_instance": None}
        if not response.get("ok"):
            return {"available": False, "reason": response.get("error") or "Erreur", "applied_instance": None}
        return {
            "available": True,
            "reason": None,
            "applied_instance": response.get("applied_instance"),
            "applied": bool(response.get("applied")),
            "lxc_state": response.get("lxc_state"),
        }

    def apply_identity(self, instance_id: str, identity: dict[str, Any]) -> dict[str, Any]:
        response = self._request({"action": "apply_identity", "instance_id": instance_id, "identity": identity})
        if not response.get("ok"):
            raise HelperError(response.get("error") or "Application de l'identité refusée")
        return response

    def reset_identity(self) -> dict[str, Any]:
        response = self._request({"action": "reset_identity"})
        if not response.get("ok"):
            raise HelperError(response.get("error") or "Réinitialisation refusée")
        return response
