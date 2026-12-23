"""Tests de l'assistant privilégié (transformations + socket)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from polydroid.helperd import (
    HelperDaemon,
    apply_to_files,
    extract_runtime_values,
    patch_lxc_config,
    render_base_prop,
    reset_files,
    strip_identity_block,
    validate_identity,
)
from polydroid.identity import generate_identity
from tests.support import SAMPLE_BASE_PROP, SAMPLE_LXC_CONFIG, make_waydroid_fixture


class HelperTransformTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="polydroid-helper-test-"))
        self.waydroid = make_waydroid_fixture(self.tmp / "waydroid")
        self.state = self.tmp / "state"
        self.iid = "a1b2c3d4"
        self.identity = generate_identity()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_prop_block_is_idempotent(self) -> None:
        once = render_base_prop(SAMPLE_BASE_PROP, self.identity, self.iid)
        twice = render_base_prop(once, self.identity, self.iid)
        self.assertEqual(once, twice)
        self.assertEqual(once.count("# >>> polydroid identity"), 1)
        self.assertIn(f"ro.product.waydroid.model={self.identity['model']}", once)
        self.assertIn(f"ro.serialno={self.identity['serial']}", once)
        stripped = strip_identity_block(once)
        self.assertEqual(stripped, SAMPLE_BASE_PROP)

    def test_lxc_patch_and_extract(self) -> None:
        original = extract_runtime_values(SAMPLE_LXC_CONFIG)
        self.assertEqual(original, {"hwaddr": "00:16:3e:f9:d3:03", "uts": "waydroid"})
        patched = patch_lxc_config(SAMPLE_LXC_CONFIG, self.identity["veth_mac"], self.identity["hostname"])
        values = extract_runtime_values(patched)
        self.assertEqual(values["hwaddr"], self.identity["veth_mac"])
        self.assertEqual(values["uts"], self.identity["hostname"])
        # Les autres lignes restent identiques.
        self.assertEqual(len(patched.splitlines()), len(SAMPLE_LXC_CONFIG.splitlines()))
        with self.assertRaises(ValueError):
            patch_lxc_config("lxc.uts.name = waydroid\n", "02:00:00:00:00:01", "android-test")

    def test_apply_then_reset_restores_original_files(self) -> None:
        result = apply_to_files(self.waydroid, self.state, self.iid, self.identity)
        self.assertEqual(result["applied_instance"], self.iid)
        prop = (self.waydroid / "waydroid_base.prop").read_text()
        cfg = (self.waydroid / "lxc" / "waydroid" / "config").read_text()
        self.assertIn(self.identity["veth_mac"], cfg)
        self.assertIn(self.identity["hostname"], cfg)
        self.assertIn("polydroid identity", prop)
        state = json.loads((self.state / "runtime.json").read_text())
        self.assertEqual(state["original"]["hwaddr"], "00:16:3e:f9:d3:03")
        self.assertEqual(state["original"]["uts"], "waydroid")

        # Une seconde application ne perd pas l'origine.
        second = generate_identity()
        apply_to_files(self.waydroid, self.state, "deadbeef", second)
        state2 = json.loads((self.state / "runtime.json").read_text())
        self.assertEqual(state2["original"], state["original"])
        self.assertEqual(state2["applied_instance"], "deadbeef")
        prop2 = (self.waydroid / "waydroid_base.prop").read_text()
        self.assertEqual(prop2.count("# >>> polydroid identity"), 1)
        self.assertNotIn(self.identity["serial"], prop2)
        self.assertIn(second["serial"], prop2)

        reset = reset_files(self.waydroid, self.state)
        self.assertTrue(reset["prop_changed"])
        self.assertTrue(reset["config_changed"])
        self.assertEqual((self.waydroid / "waydroid_base.prop").read_text(), SAMPLE_BASE_PROP)
        self.assertEqual((self.waydroid / "lxc" / "waydroid" / "config").read_text(), SAMPLE_LXC_CONFIG)
        self.assertFalse((self.state / "runtime.json").exists())

    def test_validation_rejects_bad_instance_and_identity(self) -> None:
        with self.assertRaises(ValueError):
            apply_to_files(self.waydroid, self.state, "../evil", self.identity)
        bad = dict(self.identity)
        bad["veth_mac"] = "00:11:22:33:44:55"
        with self.assertRaises(ValueError):
            validate_identity(bad)
        bad = dict(self.identity)
        bad["model"] = "x\nro.debuggable=1"
        with self.assertRaises(ValueError):
            validate_identity(bad)
        with self.assertRaises(ValueError):
            validate_identity({})


class HelperDaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="polydroid-helperd-test-"))
        self.waydroid = make_waydroid_fixture(self.tmp / "waydroid")
        self.socket_path = self.tmp / "helper.sock"
        self.owner_file = self.tmp / "owner"
        self.owner_file.write_text(f"{os.getuid()}\n", encoding="utf-8")
        self.identity = generate_identity()

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _start(self, **kwargs) -> tuple[HelperDaemon, threading.Thread]:
        daemon = HelperDaemon(
            socket_path=str(self.socket_path),
            waydroid_dir=str(self.waydroid),
            state_dir=str(self.tmp / "state"),
            owner_file=str(self.owner_file),
            skip_lxc_check=kwargs.pop("skip_lxc_check", True),
            **kwargs,
        )
        thread = threading.Thread(target=daemon.serve, daemon=True)
        thread.start()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not self.socket_path.exists():
            time.sleep(0.02)
        self.assertTrue(self.socket_path.exists(), "socket non créée")
        return daemon, thread

    def _request(self, payload: dict) -> dict:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(3)
        sock.connect(str(self.socket_path))
        sock.sendall((json.dumps(payload) + "\n").encode())
        sock.shutdown(socket.SHUT_WR)
        raw = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            raw += chunk
        sock.close()
        return json.loads(raw.decode())

    def test_socket_roundtrip_apply_status_reset(self) -> None:
        daemon, thread = self._start()
        try:
            self.assertTrue(self._request({"action": "ping"})["ok"])
            status = self._request({"action": "status"})
            self.assertTrue(status["ok"])
            self.assertFalse(status["applied"])

            applied = self._request({"action": "apply_identity", "instance_id": "a1b2c3d4", "identity": self.identity})
            self.assertTrue(applied["ok"], applied)
            self.assertEqual(applied["applied_instance"], "a1b2c3d4")
            status = self._request({"action": "status"})
            self.assertTrue(status["applied"])
            self.assertEqual(status["applied_instance"], "a1b2c3d4")

            denied = self._request({"action": "apply_identity", "instance_id": "../x", "identity": self.identity})
            self.assertFalse(denied["ok"])

            reset = self._request({"action": "reset_identity"})
            self.assertTrue(reset["ok"])
            self.assertFalse(self._request({"action": "status"})["applied"])
            self.assertEqual((self.waydroid / "lxc" / "waydroid" / "config").read_text(), SAMPLE_LXC_CONFIG)
            self.assertFalse(self._request({"action": "unknown"})["ok"])
        finally:
            daemon.stop()
            thread.join(timeout=3)

    def test_refuses_apply_when_container_is_running(self) -> None:
        fake_lxc = self.tmp / "lxc-info"
        fake_lxc.write_text("#!/bin/sh\necho RUNNING\n", encoding="utf-8")
        fake_lxc.chmod(0o755)
        daemon, thread = self._start(skip_lxc_check=False, lxc_info_bin=str(fake_lxc))
        try:
            status = self._request({"action": "status"})
            self.assertEqual(status["lxc_state"], "RUNNING")
            result = self._request({"action": "apply_identity", "instance_id": "a1b2c3d4", "identity": self.identity})
            self.assertFalse(result["ok"])
            self.assertIn("arrêté", result["error"])
            reset = self._request({"action": "reset_identity"})
            self.assertFalse(reset["ok"])
            self.assertEqual((self.waydroid / "waydroid_base.prop").read_text(), SAMPLE_BASE_PROP)
        finally:
            daemon.stop()
            thread.join(timeout=3)

    def test_missing_owner_file_denies_everything_but_nothing_crashes(self) -> None:
        self.owner_file.unlink()
        daemon, thread = self._start()
        try:
            result = self._request({"action": "ping"})
            self.assertFalse(result["ok"])
            self.assertIn("Propriétaire", result["error"])
        finally:
            daemon.stop()
            thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
