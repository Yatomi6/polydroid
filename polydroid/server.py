"""Serveur HTTP local de PolyDroid : API JSON + interface statique.

Le serveur écoute uniquement sur 127.0.0.1 par défaut. Les requêtes qui
modifient l'état exigent l'en-tête X-PolyDroid et une origine locale, ce qui
bloque les attaques CSRF et DNS-rebinding depuis un site web.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import mimetypes
import os
import re
import sys
import subprocess
import zipfile
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from . import studio, library, wallpaper, hub, store, play
from . import APP_NAME, __version__
from .engine import MAX_BACKUP_BYTES, ApiError, Engine

DEFAULT_PORT = 8765
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
ALLOWED_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
)


def _hostname_from_netloc(netloc: str) -> str:
    host = netloc.rsplit("@", 1)[-1]
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.split(":", 1)[0]


class PolyDroidHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self, address: tuple[str, int], handler, engine: Engine, web_dir: Path
    ):
        self.engine = engine
        self.web_dir = web_dir.resolve()
        super().__init__(address, handler)


class Handler(BaseHTTPRequestHandler):
    server: PolyDroidHTTPServer
    server_version = f"PolyDroid/{__version__}"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------- utilitaires
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if getattr(self.server, "quiet", False):
            return
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    def _send_bytes(
        self,
        status: int,
        data: bytes,
        content_type: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        if status >= 400:
            # A request rejected before reading its body must not reuse this socket.
            self.send_header("Connection", "close")
            self.close_connection = True
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            with contextlib.suppress(BrokenPipeError, ConnectionResetError, OSError):
                self.wfile.write(data)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, data, "application/json; charset=utf-8")

    def _send_error_json(
        self, status: int, code: str, message: str, **extra: Any
    ) -> None:
        payload: dict[str, Any] = {"ok": False, "error": code, "message": message}
        payload.update(extra)
        self._send_json(status, payload)

    def _check_host(self) -> bool:
        host = self.headers.get("Host")
        if not host:
            return False
        return _hostname_from_netloc(host) in ALLOWED_HOSTNAMES

    def _check_mutation_guard(self) -> None:
        if self.headers.get("X-PolyDroid") != "1":
            raise ApiError(
                403,
                "missing_client_header",
                "En-tête X-PolyDroid requis pour cette action.",
            )
        origin = self.headers.get("Origin")
        if origin:
            try:
                parsed = urlsplit(origin)
            except ValueError as exc:
                raise ApiError(403, "forbidden_origin", "Origine interdite.") from exc
            if parsed.scheme != "http" or parsed.hostname not in ALLOWED_HOSTNAMES:
                raise ApiError(403, "forbidden_origin", "Origine interdite.")
            host = self.headers.get("Host") or ""
            if parsed.netloc and host and parsed.port is not None:
                host_port = host.rsplit(":", 1)[-1] if not host.endswith("]") else ""
                if host_port.isdigit() and str(parsed.port) != host_port:
                    raise ApiError(403, "forbidden_origin", "Origine interdite.")

    def _read_json(self, allow_empty: bool = False) -> dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            if allow_empty:
                return {}
            raise ApiError(411, "length_required", "Taille de requête manquante.")
        try:
            length = int(length_header)
        except ValueError as exc:
            raise ApiError(
                400, "invalid_request", "En-tête Content-Length invalide."
            ) from exc
        if length < 0 or length > 8_388_608:
            raise ApiError(413, "request_too_large", "Requête trop volumineuse.")
        if length == 0:
            if allow_empty:
                return {}
            raise ApiError(400, "empty_body", "Corps JSON attendu.")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ApiError(400, "invalid_json", "JSON invalide.") from exc
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_json", "Un objet JSON est attendu.")
        return data

    def _query_flag(self, values: list[str] | None, default: bool) -> bool:
        if not values:
            return default
        raw = values[0].strip().lower()
        if raw in ("1", "true", "yes", "on"):
            return True
        if raw in ("0", "false", "no", "off"):
            return False
        raise ApiError(400, "invalid_query", "Valeur booléenne invalide dans l'URL.")

    # ------------------------------------------------------------- méthodes HTTP
    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("HEAD")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def do_PUT(self) -> None:  # noqa: N802
        self._send_error_json(405, "method_not_allowed", "Méthode non autorisée.")

    def _dispatch(self, method: str) -> None:
        try:
            if not self._check_host():
                raise ApiError(403, "forbidden_host", "Nom d'hôte non autorisé.")
            parsed = urlsplit(self.path)
            path = parsed.path or "/"
            if path.startswith("/api/") or path == "/api":
                if method in ("POST", "PATCH", "DELETE", "PUT"):
                    self._check_mutation_guard()
                segments = [unquote(part) for part in path.split("/") if part]
                self._handle_api(
                    method, segments, parse_qs(parsed.query, keep_blank_values=True)
                )
            elif method in ("GET", "HEAD"):
                self._serve_static(unquote(path))
            else:
                raise ApiError(405, "method_not_allowed", "Méthode non autorisée.")
        except ApiError as exc:
            self._send_error_json(exc.status, exc.code, exc.message, **exc.extra)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # garde-fou
            traceback.print_exc()
            with contextlib.suppress(Exception):
                self._send_error_json(
                    500, "internal_error", "Erreur interne du serveur."
                )

    # ------------------------------------------------------------------- API
    def _handle_api(
        self, method: str, segments: list[str], query: dict[str, list[str]]
    ) -> None:
        engine = self.server.engine
        if len(segments) < 2 or segments[0] != "api":
            raise ApiError(404, "not_found", "Ressource introuvable.")
        parts = segments[1:]
        if method == "GET" and len(parts) == 2 and parts[0] == "play-icon":
            try:
                data, kind = play.image(parts[1])
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                raise ApiError(404, "icon_missing", "Icône indisponible.") from exc
            self._send_bytes(200, data, kind)
            return
        if method == "GET" and len(parts) == 2 and parts[0] == "icons":
            try:
                data, kind = store.catalog_icon(engine, parts[1])
            except (ApiError, OSError, subprocess.SubprocessError) as exc:
                raise ApiError(404, "icon_missing", "Icône indisponible.") from exc
            self._send_bytes(200, data, kind)
            return
        if method == "POST" and len(parts) == 2 and parts[0] == "hub":
            try:
                result = hub.dispatch(
                    engine, parts[1], self._read_json(allow_empty=True)
                )
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                subprocess.SubprocessError,
                zipfile.BadZipFile,
            ) as exc:
                raise ApiError(
                    400, "hub", str(exc)[:350] or "Impossible de réaliser l’action."
                ) from exc
            self._send_json(200, {"ok": True, **result})
            return

        if (
            method == "POST"
            and len(parts) == 2
            and parts[0] in ("library", "wallpaper")
        ):
            try:
                if parts[0] == "library":
                    result = library.library(
                        engine, parts[1], self._read_json(allow_empty=True)
                    )
                else:
                    iid = (query.get("instance") or [None])[0]
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 <= size <= wallpaper.LIMIT:
                        raise ApiError(413, "wallpaper_size", "Fond limité à 8 Mio.")
                    content = self.rfile.read(size)
                    with engine._exclusive("fond"):
                        result = wallpaper.configure(engine, iid, parts[1], content)
                self._send_json(200, {"ok": True, **result})
            except (OSError, ValueError) as err:
                raise ApiError(400, "media", str(err)) from err
            return
        # /api/health
        if parts == ["health"] and method == "GET":
            self._send_json(200, {"ok": True, "app": APP_NAME, "version": __version__})
            return

        # /api/overview
        if parts == ["overview"] and method == "GET":
            self._send_json(200, {"ok": True, "overview": engine.overview()})
            return

        # /api/settings
        if parts == ["settings"] and method == "POST":
            body = self._read_json()
            engine.set_settings(body)
            self._send_json(200, {"ok": True, "overview": engine.overview()})
            return

        # /api/dnd
        if parts == ["dnd"] and method == "POST":
            body = self._read_json()
            if "enabled" not in body:
                raise ApiError(400, "invalid_body", "Champ « enabled » attendu.")
            engine.set_dnd(body["enabled"])
            self._send_json(200, {"ok": True, "overview": engine.overview()})
            return

        # /api/external/stop
        if parts == ["external", "stop"] and method == "POST":
            self._read_json(allow_empty=True)
            result = engine.stop_external()
            self._send_json(
                200, {"ok": True, "result": result, "overview": engine.overview()}
            )
            return

        # /api/instances
        if parts == ["instances"]:
            if method == "GET":
                self._send_json(200, {"ok": True, "overview": engine.overview()})
                return
            if method == "POST":
                body = self._read_json()
                meta = engine.create_instance(
                    body.get("name", ""),
                    body.get("color", "violet"),
                    body.get("notes", ""),
                    body.get("profile"),
                )
                self._send_json(
                    201,
                    {
                        "ok": True,
                        "instance_id": meta["id"],
                        "overview": engine.overview(),
                    },
                )
                return

        if len(parts) >= 2 and parts[0] == "instances":
            instance_id = parts[1]
            rest = parts[2:]
            if len(rest) == 2 and rest[0] == "studio" and method == "POST":
                if rest[1] == "queue":
                    self._handle_apk_upload(instance_id, query, queue=True)
                    return
                try:
                    if rest[1] == "library":
                        result = library.use(engine, instance_id, self._read_json())
                    else:
                        result = studio.handle(
                            engine,
                            instance_id,
                            rest[1],
                            self._read_json(allow_empty=True),
                        )
                except (
                    OSError,
                    TimeoutError,
                    studio.subprocess.SubprocessError,
                ) as err:
                    raise ApiError(502, "studio_io", str(err)) from err
                self._send_json(200, {"ok": True, **result})
                return
            if not rest and method == "PATCH":
                body = self._read_json()
                engine.update_instance(instance_id, body)
                self._send_json(200, {"ok": True, "overview": engine.overview()})
                return
            if not rest and method == "DELETE":
                backup = self._query_flag(query.get("backup"), False)
                result = engine.delete_instance(instance_id, backup=backup)
                self._send_json(
                    200, {"ok": True, "result": result, "overview": engine.overview()}
                )
                return
            if rest == ["start"] and method == "POST":
                body = self._read_json(allow_empty=True)
                open_ui = body.get("open_ui") if "open_ui" in body else None
                switch = body.get("switch", False)
                result = engine.start_instance(
                    instance_id, open_ui=open_ui, switch=switch
                )
                self._send_json(
                    200, {"ok": True, "result": result, "overview": engine.overview()}
                )
                return
            if rest == ["stop"] and method == "POST":
                self._read_json(allow_empty=True)
                result = engine.stop_instance(instance_id)
                self._send_json(
                    200, {"ok": True, "result": result, "overview": engine.overview()}
                )
                return
            if rest == ["open"] and method == "POST":
                self._read_json(allow_empty=True)
                result = engine.open_instance_ui(instance_id)
                self._send_json(200, {"ok": True, "result": result})
                return
            if rest == ["rotate-identity"] and method == "POST":
                self._read_json(allow_empty=True)
                result = engine.rotate_identity(instance_id)
                self._send_json(
                    200, {"ok": True, "result": result, "overview": engine.overview()}
                )
                return
            if rest == ["log"] and method == "GET":
                self._send_json(200, {"ok": True, **engine.instance_log(instance_id)})
                return
            if rest == ["backups"] and method == "POST":
                body = self._read_json(allow_empty=True)
                note = body.get("note")
                summary = engine.create_backup(instance_id, note=note)
                self._send_json(
                    201, {"ok": True, "backup": summary, "overview": engine.overview()}
                )
                return
            if rest == ["apps"] and method == "GET":
                refresh = self._query_flag(query.get("refresh"), True)
                result = engine.apps_list(instance_id, refresh=refresh)
                self._send_json(200, {"ok": True, **result})
                return
            if rest == ["apps", "install"] and method == "POST":
                self._handle_apk_upload(instance_id, query)
                return
            if (
                len(rest) == 3
                and rest[0] == "apps"
                and rest[2] == "launch"
                and method == "POST"
            ):
                self._read_json(allow_empty=True)
                result = engine.launch_app(instance_id, rest[1])
                self._send_json(200, {"ok": True, "result": result})
                return
            if len(rest) == 2 and rest[0] == "apps" and method == "DELETE":
                result = engine.remove_app(instance_id, rest[1])
                self._send_json(
                    200, {"ok": True, "result": result, "overview": engine.overview()}
                )
                return

        # /api/backups
        if parts == ["backups"] and method == "GET":
            instance_id = query.get("instance", [None])[0]
            data = engine.list_backups(instance_id)
            self._send_json(200, {"ok": True, **data})
            return
        if len(parts) >= 2 and parts[0] == "backups":
            filename = parts[1]
            if len(parts) == 2 and method == "DELETE":
                result = engine.delete_backup(filename)
                self._send_json(
                    200, {"ok": True, "result": result, "overview": engine.overview()}
                )
                return
            if len(parts) == 3 and parts[2] == "restore" and method == "POST":
                body = self._read_json(allow_empty=True)
                safety = body.get("safety_backup", True)
                result = engine.restore_backup(filename, safety_backup=safety)
                self._send_json(
                    200, {"ok": True, "result": result, "overview": engine.overview()}
                )
                return
            if len(parts) == 3 and parts[2] == "download" and method == "GET":
                path = engine._backup_path(filename)
                self._send_download(path, filename)
                return

        raise ApiError(404, "not_found", "Ressource introuvable.")

    def _handle_apk_upload(
        self, instance_id: str, query: dict[str, list[str]], queue=False
    ) -> None:
        engine = self.server.engine
        if queue:
            engine._load_meta(instance_id)
        else:
            engine.ensure_apps_running(instance_id)
        length_header = self.headers.get("Content-Length")
        try:
            length = int(length_header or "")
        except ValueError as exc:
            raise ApiError(
                411, "length_required", "Taille du fichier APK manquante."
            ) from exc
        if length <= 0:
            raise ApiError(400, "empty_apk", "Le fichier APK est vide.")
        if length > MAX_BACKUP_BYTES:
            raise ApiError(
                413, "apk_too_large", "Fichier trop volumineux (limite : 2 Gio)."
            )
        original_name = (query.get("name") or ["application.apk"])[0][:200]
        target = engine.new_upload_path(instance_id)
        try:
            remaining = length
            with open(target, "wb") as fh:
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ApiError(
                            400, "upload_interrupted", "Téléversement interrompu."
                        )
                    fh.write(chunk)
                    remaining -= len(chunk)
            if queue:
                result = studio.handle(
                    engine, instance_id, "queue", {"name": original_name}, target
                )
            else:
                result = engine.install_apk(
                    instance_id, target, original_name=original_name
                )
        except BaseException:
            with contextlib.suppress(OSError):
                target.unlink()
            raise
        self._send_json(
            200, {"ok": True, "result": result, "overview": engine.overview()}
        )

    def _send_download(self, path: Path, filename: str) -> None:
        try:
            size = path.stat().st_size
            fh = open(path, "rb")
        except OSError as exc:
            raise ApiError(404, "backup_not_found", "Sauvegarde introuvable.") from exc
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Length", str(size))
            self.send_header(
                "Content-Disposition", f'attachment; filename="{filename}"'
            )
            self.send_header("Cache-Control", "no-store")
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)
        finally:
            fh.close()

    # ---------------------------------------------------------------- statique
    def _serve_static(self, raw_path: str) -> None:
        if "\x00" in raw_path or "\\" in raw_path:
            raise ApiError(404, "not_found", "Ressource introuvable.")
        rel = raw_path.lstrip("/") or "index.html"
        parts = [part for part in rel.split("/") if part]
        if any(part in ("..", ".") for part in parts):
            raise ApiError(404, "not_found", "Ressource introuvable.")
        web_dir = self.server.web_dir
        candidate = (web_dir / Path(*parts)).resolve()
        try:
            candidate.relative_to(web_dir)
        except ValueError as exc:
            raise ApiError(404, "not_found", "Ressource introuvable.") from exc
        if candidate.is_dir():
            candidate = candidate / "index.html"
        if not candidate.is_file():
            raise ApiError(404, "not_found", "Ressource introuvable.")
        ctype = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
        if candidate.suffix in (".html", ".css", ".js", ".svg", ".json"):
            ctype += "; charset=utf-8"
        extra: dict[str, str] = {}
        if candidate.suffix == ".html":
            extra["Content-Security-Policy"] = CSP
        try:
            data = candidate.read_bytes()
        except OSError as exc:
            raise ApiError(404, "not_found", "Ressource introuvable.") from exc
        self._send_bytes(200, data, ctype, extra)


def create_server(
    engine: Engine,
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    web_dir: Path | None = None,
    quiet: bool = False,
) -> PolyDroidHTTPServer:
    server = PolyDroidHTTPServer(
        (host, port), Handler, engine, Path(web_dir or WEB_DIR)
    )
    server.quiet = quiet  # type: ignore[attr-defined]
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=f"{APP_NAME} — gestionnaire multi-instance Waydroid"
    )
    parser.add_argument(
        "--host", default="127.0.0.1", help="Adresse d'écoute (127.0.0.1 par défaut)"
    )
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("POLYDROID_PORT", DEFAULT_PORT))
    )
    parser.add_argument(
        "--home",
        default=None,
        help="Dossier de données PolyDroid (défaut : ~/.local/share/polydroid)",
    )
    parser.add_argument("--web-dir", default=None, help="Dossier de l'interface web")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "Refus : PolyDroid doit écouter sur l'interface locale (127.0.0.1).",
            file=sys.stderr,
        )
        return 2
    engine = Engine(home=args.home or None)
    server = create_server(
        engine,
        args.host,
        args.port,
        Path(args.web_dir) if args.web_dir else None,
        quiet=args.quiet,
    )
    host, port = server.server_address[:2]
    display_host = "127.0.0.1" if host in ("127.0.0.1", "0.0.0.0", "") else host
    print(
        f"{APP_NAME} {__version__} — interface : http://{display_host}:{port}",
        flush=True,
    )
    print(
        "Ctrl+C pour quitter (les sessions Waydroid restent gérées par PolyDroid).",
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nArrêt de PolyDroid.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
