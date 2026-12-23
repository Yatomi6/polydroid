"""Tests HTTP de l'API et des protections locales."""

from __future__ import annotations

import http.client
import json
import threading
import unittest
from pathlib import Path
from urllib.parse import quote

from polydroid.server import create_server
from tests.support import ROOT, engine_harness


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._cm = engine_harness()
        self.h = self._cm.__enter__()
        self.server = create_server(self.h.engine, "127.0.0.1", 0, web_dir=ROOT / "web", quiet=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self._cm.__exit__(None, None, None)

    def request(self, method: str, path: str, body=None, *, guard: bool = True,
                origin: str | None = "local", headers: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        hdrs: dict[str, str] = {}
        if headers:
            hdrs.update(headers)
        if guard and method in ("POST", "PATCH", "DELETE"):
            hdrs.setdefault("X-PolyDroid", "1")
        if origin == "local" and method in ("POST", "PATCH", "DELETE"):
            hdrs.setdefault("Origin", f"http://127.0.0.1:{self.port}")
        elif origin and origin != "local":
            hdrs.setdefault("Origin", origin)
        payload = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                payload = bytes(body)
            else:
                payload = json.dumps(body).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        result = (resp.status, dict(resp.getheaders()), data)
        conn.close()
        return result

    def json_request(self, method: str, path: str, body=None, **kwargs):
        status, headers, data = self.request(method, path, body, **kwargs)
        return status, headers, json.loads(data.decode("utf-8"))

    def test_static_files_and_security_headers(self) -> None:
        status, headers, data = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("Content-Type", ""))
        self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn(b"PolyDroid", data)
        for path in ("/styles.css", "/app.js", "/favicon.svg"):
            status, _, _ = self.request("GET", path)
            self.assertEqual(status, 200, path)
        status, _, _ = self.request("GET", "/..%2f..%2fetc/passwd")
        self.assertEqual(status, 404)
        status, _, _ = self.request("GET", "/api/health")
        self.assertEqual(status, 200)

    def test_host_header_is_checked(self) -> None:
        status, _, data = self.json_request("GET", "/api/overview", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(data["error"], "forbidden_host")
        status, _, _ = self.json_request("GET", "/api/overview")
        self.assertEqual(status, 200)

    def test_mutations_require_client_header_and_local_origin(self) -> None:
        status, _, data = self.json_request("POST", "/api/instances", {"name": "Test"}, guard=False)
        self.assertEqual(status, 403)
        self.assertEqual(data["error"], "missing_client_header")
        status, _, data = self.json_request("POST", "/api/instances", {"name": "Test"}, origin="https://evil.example")
        self.assertEqual(status, 403)
        self.assertEqual(data["error"], "forbidden_origin")
        status, _, data = self.json_request("POST", "/api/instances", {"name": "Test"}, origin=f"http://127.0.0.1:{self.port + 1}")
        self.assertEqual(status, 403)
        self.assertEqual(data["error"], "forbidden_origin")

    def test_full_api_flow(self) -> None:
        status, headers, data = self.json_request("GET", "/api/overview")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["overview"]["app"]["name"], "PolyDroid")

        status, _, data = self.json_request("POST", "/api/instances", {"name": "Gaming", "color": "violet"})
        self.assertEqual(status, 201)
        iid = data["instance_id"]
        self.assertEqual(len(data["overview"]["instances"]), 1)

        # Doublon et JSON invalide.
        status, _, data = self.json_request("POST", "/api/instances", {"name": "gaming"})
        self.assertEqual(status, 409)
        self.assertEqual(data["error"], "duplicate_name")
        status, headers, raw = self.request("POST", "/api/instances", b"{not json", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)

        # Modification.
        status, _, data = self.json_request("PATCH", f"/api/instances/{iid}", {"color": "cyan", "notes": "Test API"})
        self.assertEqual(status, 200)
        self.assertEqual(data["overview"]["instances"][0]["color"], "cyan")

        # Démarrage.
        status, _, data = self.json_request("POST", f"/api/instances/{iid}/start", {"open_ui": False})
        self.assertEqual(status, 200)
        self.assertTrue(data["result"]["started"])
        self.assertEqual(data["overview"]["active"]["instance_id"], iid)

        # Applications.
        status, _, apps = self.json_request("GET", f"/api/instances/{iid}/apps")
        self.assertEqual(status, 200)
        self.assertTrue(apps["running"])
        self.assertGreaterEqual(len(apps["apps"]), 3)
        status, _, launched = self.json_request("POST", f"/api/instances/{iid}/apps/com.android.settings/launch", {})
        self.assertEqual(status, 200)
        apk = b"PK\x03\x04contenu-apk"
        status, headers, response = self.request("POST", f"/api/instances/{iid}/apps/install?name=Demo.apk", apk,
                                                 headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(status, 200, response[:200])
        result = json.loads(response)
        self.assertTrue(any(a["package"].startswith("org.polydroid.demo.") for a in result["result"]["apps"]))

        # Journal et écran.
        status, _, log = self.json_request("GET", f"/api/instances/{iid}/log")
        self.assertEqual(status, 200)
        self.assertIn("PolyDroid", log["text"])
        status, _, opened = self.json_request("POST", f"/api/instances/{iid}/open", {})
        self.assertEqual(status, 200)

        # Sauvegarde interdite en cours, puis possible après arrêt.
        status, _, data = self.json_request("POST", f"/api/instances/{iid}/backups", {})
        self.assertEqual(status, 409)
        status, _, data = self.json_request("POST", f"/api/instances/{iid}/stop", {})
        self.assertEqual(status, 200)
        self.assertIsNone(data["overview"]["active"])
        status, _, data = self.json_request("POST", f"/api/instances/{iid}/backups", {"note": "API"})
        self.assertEqual(status, 201)
        filename = data["backup"]["filename"]

        status, _, listed = self.json_request("GET", "/api/backups")
        self.assertEqual(status, 200)
        self.assertEqual(listed["count"], 1)
        status, headers, raw = self.request("GET", f"/api/backups/{filename}/download")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertEqual(raw[:2], b"\x1f\x8b")
        status, _, data = self.json_request("DELETE", f"/api/backups/{filename}")
        self.assertEqual(status, 200)
        self.assertEqual(data["overview"]["backups"]["count"], 0)

        # Rotation d'identité.
        status, _, data = self.json_request("POST", f"/api/instances/{iid}/rotate-identity", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["result"]["revision"], 2)

        # DND et réglages.
        status, _, data = self.json_request("POST", "/api/dnd", {"enabled": True})
        self.assertEqual(status, 200)
        self.assertEqual(data["overview"]["runtime"]["omarchy"]["dnd"], "on")
        status, _, data = self.json_request("POST", "/api/settings", {"dnd_on_start": False})
        self.assertEqual(status, 200)
        self.assertFalse(data["overview"]["settings"]["dnd_on_start"])
        status, _, data = self.json_request("POST", "/api/dnd", {"enabled": False})
        self.assertEqual(status, 200)

        # Suppression sans sauvegarde.
        status, _, data = self.json_request("DELETE", f"/api/instances/{iid}?backup=false")
        self.assertEqual(status, 200)
        self.assertIsNone(data["result"]["backup"])
        self.assertEqual(data["overview"]["instances"], [])
        status, _, data = self.json_request("GET", f"/api/instances/{iid}/log")
        self.assertEqual(status, 404)
        status, _, data = self.json_request("GET", "/api/inconnu")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
