"""Tests du moteur PolyDroid avec un faux Waydroid et un faux Omarchy."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import unittest
from pathlib import Path

from polydroid.engine import ApiError
from tests.support import (
    SAMPLE_SSAID_XML,
    engine_harness,
    read_dnd,
    wait_until,
    write_dnd,
)


def populate_android_data(engine, instance_id: str) -> None:
    data = engine._data_dir(instance_id)
    user_dir = data / "system" / "users" / "0"
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / "settings_ssaid.xml").write_text(SAMPLE_SSAID_XML, encoding="utf-8")
    db_dir = data / "data" / "com.google.android.gsf" / "databases"
    db_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_dir / "gservices.db")
    conn.execute("CREATE TABLE IF NOT EXISTS main (name TEXT, value TEXT)")
    conn.execute("DELETE FROM main WHERE name = 'android_id'")
    conn.execute("INSERT INTO main VALUES ('android_id', '4111111111111111111')")
    conn.commit()
    conn.close()


class EngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self._cm = engine_harness()
        self.h = self._cm.__enter__()
        self.engine = self.h.engine

    def tearDown(self) -> None:
        self._cm.__exit__(None, None, None)

    def _overview_instance(self, instance_id: str) -> dict:
        return next(i for i in self.engine.overview()["instances"] if i["id"] == instance_id)

    # ------------------------------------------------------------- création
    def test_create_update_and_validation(self) -> None:
        a = self.engine.create_instance("Gaming", "violet")
        b = self.engine.create_instance("Travail", "cyan", "Comptes pro")
        self.assertRegex(a["id"], r"^[0-9a-f]{8}$")
        self.assertNotEqual(a["id"], b["id"])
        data_a = self.engine._data_dir(a["id"])
        data_b = self.engine._data_dir(b["id"])
        self.assertTrue(data_a.is_dir())
        self.assertTrue(data_b.is_dir())
        self.assertNotEqual(data_a, data_b)
        self.assertNotEqual(a["identity"]["veth_mac"], b["identity"]["veth_mac"])
        self.assertEqual(a["settings"], {"auto_rotate": False, "auto_open_ui": True})
        self.assertTrue((self.engine._meta_path(a["id"])).is_file())

        with self.assertRaises(ApiError) as ctx:
            self.engine.create_instance("gaming")
        self.assertEqual(ctx.exception.code, "duplicate_name")
        with self.assertRaises(ApiError):
            self.engine.create_instance("   ")
        with self.assertRaises(ApiError):
            self.engine.create_instance("Test", "noir")
        with self.assertRaises(ApiError):
            self.engine.create_instance("Test", "rose", "x" * 281)

        overview = self.engine.overview()
        self.assertEqual(overview["app"]["name"], "PolyDroid")
        self.assertEqual(len(overview["instances"]), 2)
        self.assertEqual(overview["runtime"]["waydroid"]["version"], "1.6.3")
        self.assertTrue(overview["runtime"]["waydroid"]["initialized"])
        self.assertTrue(overview["runtime"]["omarchy"]["available"])
        self.assertEqual(overview["runtime"]["omarchy"]["dnd"], "off")
        self.assertTrue(overview["runtime"]["helper"]["available"])
        self.assertIsNone(overview["active"])
        self.assertNotIn("seed", overview["instances"][0]["identity"])

        updated = self.engine.update_instance(a["id"], {
            "name": "Soirée", "color": "amber", "notes": "Tests de jeux",
            "settings": {"auto_rotate": True, "auto_open_ui": False},
        })
        self.assertEqual(updated["name"], "Soirée")
        self.assertEqual(updated["color"], "amber")
        self.assertEqual(updated["notes"], "Tests de jeux")
        self.assertEqual(updated["settings"], {"auto_rotate": True, "auto_open_ui": False})
        with self.assertRaises(ApiError) as ctx:
            self.engine.update_instance(b["id"], {"name": "soirée"})
        self.assertEqual(ctx.exception.code, "duplicate_name")
        with self.assertRaises(ApiError):
            self.engine.update_instance(a["id"], {"settings": {"auto_rotate": "oui"}})
        with self.assertRaises(ApiError):
            self.engine.update_instance(a["id"], {"identity": {}})

    # --------------------------------------------------------- cycle de vie
    def test_start_stop_switch_dnd_and_identity_helper(self) -> None:
        a = self.engine.create_instance("Gaming", "violet")
        b = self.engine.create_instance("Travail", "cyan")

        result = self.engine.start_instance(a["id"], open_ui=False)
        self.assertTrue(result["started"])
        self.assertTrue(result["helper_applied"])
        self.assertTrue(result["dnd_changed"])
        self.assertEqual(read_dnd(self.h), "on")
        session = json.loads((self.h.fake_state / "session.json").read_text())
        self.assertEqual(session["xdg"], str(self.engine._xdg_dir(a["id"])))
        helper_state = json.loads((self.h.helper_state / "runtime.json").read_text())
        self.assertEqual(helper_state["applied_instance"], a["id"])
        prop = (self.h.waydroid_dir / "waydroid_base.prop").read_text()
        self.assertIn(a["identity"]["serial"], prop)
        self.assertIn(a["identity"]["veth_mac"], (self.h.waydroid_dir / "lxc" / "waydroid" / "config").read_text())

        overview = self.engine.overview()
        self.assertTrue(overview["runtime"]["session"]["running"])
        self.assertFalse(overview["runtime"]["session"]["external"])
        self.assertEqual(overview["active"]["instance_id"], a["id"])
        self.assertEqual(overview["runtime"]["helper"]["applied_instance"], a["id"])
        info_a = self._overview_instance(a["id"])
        info_b = self._overview_instance(b["id"])
        self.assertEqual(info_a["status"], "running")
        self.assertTrue(info_a["can_stop"])
        self.assertFalse(info_a["can_backup"])
        self.assertTrue(info_b["can_start"])  # B peut démarrer via un basculement
        self.assertTrue(info_b["switch_needed"])

        with self.assertRaises(ApiError) as ctx:
            self.engine.start_instance(b["id"], open_ui=False)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.code, "instance_active")
        self.assertEqual(ctx.exception.extra.get("active_instance_id"), a["id"])
        self.assertEqual(self.engine.overview()["active"]["instance_id"], a["id"])

        result = self.engine.start_instance(b["id"], open_ui=False, switch=True)
        self.assertTrue(result["started"])
        overview = self.engine.overview()
        self.assertEqual(overview["active"]["instance_id"], b["id"])
        info_a = self._overview_instance(a["id"])
        self.assertEqual(info_a["status"], "stopped")
        self.assertIsNotNone(info_a["last_stopped_at"])
        self.assertEqual(read_dnd(self.h), "on")
        helper_state = json.loads((self.h.helper_state / "runtime.json").read_text())
        self.assertEqual(helper_state["applied_instance"], b["id"])
        prop = (self.h.waydroid_dir / "waydroid_base.prop").read_text()
        self.assertIn(b["identity"]["serial"], prop)
        self.assertNotIn(a["identity"]["serial"], prop)
        session = json.loads((self.h.fake_state / "session.json").read_text())
        self.assertEqual(session["xdg"], str(self.engine._xdg_dir(b["id"])))

        result = self.engine.stop_instance(b["id"])
        self.assertTrue(result["stopped"])
        self.assertEqual(read_dnd(self.h), "off")
        self.assertFalse((self.h.helper_state / "runtime.json").exists())
        self.assertNotIn("polydroid identity", (self.h.waydroid_dir / "waydroid_base.prop").read_text())
        self.assertNotIn(b["identity"]["veth_mac"], (self.h.waydroid_dir / "lxc" / "waydroid" / "config").read_text())
        overview = self.engine.overview()
        self.assertIsNone(overview["active"])
        self.assertFalse(overview["runtime"]["session"]["running"])
        self.assertEqual(self._overview_instance(b["id"])["status"], "stopped")
        again = self.engine.stop_instance(b["id"])
        self.assertTrue(again.get("already_stopped"))

    def test_dnd_previous_state_is_preserved(self) -> None:
        a = self.engine.create_instance("Gaming")
        write_dnd(self.h, "on")
        result = self.engine.start_instance(a["id"], open_ui=False)
        self.assertFalse(result["dnd_changed"])
        self.assertEqual(read_dnd(self.h), "on")
        self.engine.stop_instance(a["id"])
        self.assertEqual(read_dnd(self.h), "on")

        write_dnd(self.h, "off")
        self.engine.set_settings({"dnd_on_start": False})
        result = self.engine.start_instance(a["id"], open_ui=False)
        self.assertFalse(result["dnd_changed"])
        self.assertEqual(read_dnd(self.h), "off")
        self.engine.stop_instance(a["id"])
        self.assertEqual(read_dnd(self.h), "off")

    def test_open_ui_and_log(self) -> None:
        a = self.engine.create_instance("Gaming")
        self.engine.start_instance(a["id"], open_ui=False)
        result = self.engine.open_instance_ui(a["id"])
        self.assertTrue(result["opened"])
        self.assertTrue(wait_until(lambda: (self.h.fake_state / "ui_count.txt").exists()))
        self.assertEqual((self.h.fake_state / "ui_count.txt").read_text().strip(), "1")
        self.engine.stop_instance(a["id"])
        log = self.engine.instance_log(a["id"])
        self.assertIn("PolyDroid : démarrage de session", log["text"])
        with self.assertRaises(ApiError) as ctx:
            self.engine.open_instance_ui(a["id"])
        self.assertEqual(ctx.exception.code, "not_running")

    # ------------------------------------------------------------- identité
    def test_rotation_manual_and_automatic(self) -> None:
        a = self.engine.create_instance("Gaming")
        populate_android_data(self.engine, a["id"])
        before = self.engine.overview()["instances"][0]["identity"]
        self.assertEqual(len(before["ssaid_userkey"]), 64)
        old_ssaid = before["ssaid_userkey"]
        old_macs = {before["veth_mac"], before["wifi_mac"], before["bt_mac"]}

        result = self.engine.rotate_identity(a["id"])
        self.assertEqual(result["revision"], 2)
        self.assertEqual(result["rotation_count"], 1)
        self.assertEqual(result["report"]["ssaid_rows"], 3)
        self.assertTrue(result["report"]["gsf_updated"])
        after = self.engine.overview()["instances"][0]["identity"]
        self.assertNotEqual(after["ssaid_userkey"], old_ssaid)
        self.assertRegex(after["gsf_id"], r"^\d{19}$")
        self.assertNotEqual(after["serial"], before["serial"])
        self.assertTrue(old_macs.isdisjoint({after["veth_mac"], after["wifi_mac"], after["bt_mac"]}))

        self.engine.update_instance(a["id"], {"settings": {"auto_rotate": True}})
        result = self.engine.start_instance(a["id"], open_ui=False)
        self.assertTrue(result["started"])
        meta = self.engine._load_meta(a["id"])
        self.assertEqual(meta["identity_revision"], 3)
        prop = (self.h.waydroid_dir / "waydroid_base.prop").read_text()
        self.assertIn(meta["identity"]["serial"], prop)
        self.assertIn(meta["identity"]["veth_mac"], (self.h.waydroid_dir / "lxc" / "waydroid" / "config").read_text())

        with self.assertRaises(ApiError) as ctx:
            self.engine.rotate_identity(a["id"])
        self.assertEqual(ctx.exception.code, "instance_active")
        self.engine.stop_instance(a["id"])
        result = self.engine.rotate_identity(a["id"])
        self.assertEqual(result["revision"], 4)

    def test_rotation_before_first_boot_is_safe(self) -> None:
        a = self.engine.create_instance("Gaming")
        result = self.engine.rotate_identity(a["id"])
        self.assertEqual(result["report"]["ssaid_rows"], 0)
        self.assertFalse(result["report"]["gsf_updated"])
        self.assertEqual(result["revision"], 2)
        live = result["live_identity"]
        self.assertFalse(live["has_android_data"])

    # ---------------------------------------------------------- sauvegardes
    def test_backup_restore_and_delete(self) -> None:
        a = self.engine.create_instance("Gaming")
        populate_android_data(self.engine, a["id"])
        data = self.engine._data_dir(a["id"])
        (data / "marker.txt").write_text("version-1", encoding="utf-8")

        with self.assertRaises(ApiError) as ctx:
            self.engine.start_instance("deadbeef", open_ui=False)
        self.assertEqual(ctx.exception.status, 404)

        # Sauvegarde interdite en cours d'exécution.
        self.engine.start_instance(a["id"], open_ui=False)
        with self.assertRaises(ApiError) as ctx:
            self.engine.create_backup(a["id"])
        self.assertEqual(ctx.exception.code, "instance_active")
        self.engine.stop_instance(a["id"])

        backup = self.engine.create_backup(a["id"], note="État initial")
        self.assertTrue(backup["valid"])
        self.assertTrue(backup["has_checksum"])
        self.assertEqual(backup["kind"], "manual")
        self.assertGreater(backup["size_bytes"], 0)
        self.assertTrue((self.engine.backups_dir / backup["filename"]).is_file())
        self.assertTrue((self.engine.backups_dir / (backup["filename"] + ".sha256")).is_file())
        listed = self.engine.list_backups(a["id"])
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["backups"][0]["notes"], "État initial")
        self.assertEqual(self.engine.overview()["backups"]["count"], 1)

        # On modifie les données et l'identité, puis on restaure.
        (data / "marker.txt").write_text("version-2", encoding="utf-8")
        rotated = self.engine.rotate_identity(a["id"])
        self.assertEqual(rotated["revision"], 2)
        restored = self.engine.restore_backup(backup["filename"], safety_backup=True)
        self.assertIsNotNone(restored["safety_backup"])
        self.assertEqual((data / "marker.txt").read_text(encoding="utf-8"), "version-1")
        info = self.engine.overview()["instances"][0]
        self.assertEqual(info["identity_revision"], 1)
        self.assertEqual(info["identity"]["serial"], a["identity"]["serial"])
        self.assertEqual(info["identity"]["ssaid_userkey"], "ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789")
        listed = self.engine.list_backups(a["id"])
        self.assertEqual(listed["count"], 2)
        self.assertEqual({b["kind"] for b in listed["backups"]}, {"manual", "pre-restore"})
        self.assertTrue(all(b["instance_exists"] for b in listed["backups"]))

        # Restauration interdite en cours d'exécution.
        self.engine.start_instance(a["id"], open_ui=False)
        with self.assertRaises(ApiError) as ctx:
            self.engine.restore_backup(backup["filename"])
        self.assertEqual(ctx.exception.code, "instance_active")
        self.engine.stop_instance(a["id"])

        # Somme de contrôle altérée.
        sidecar = self.engine.backups_dir / (restored["safety_backup"]["filename"] + ".sha256")
        sidecar.write_text("0" * 64 + "  fichier\n", encoding="utf-8")
        with self.assertRaises(ApiError) as ctx:
            self.engine.restore_backup(restored["safety_backup"]["filename"], safety_backup=False)
        self.assertEqual(ctx.exception.code, "backup_corrupted")

        # Noms de sauvegarde dangereux refusés.
        for bad in ("../state.json", "abc.tar.gz", "/etc/passwd"):
            with self.assertRaises(ApiError):
                self.engine.delete_backup(bad)

        # Suppression d'instance avec sauvegarde automatique conservée.
        deleted = self.engine.delete_instance(a["id"], backup=True)
        self.assertIsNotNone(deleted["backup"])
        self.assertEqual(deleted["backup"]["kind"], "pre-delete")
        self.assertFalse(self.engine._inst_dir(a["id"]).exists())
        self.assertEqual(len(self.engine.overview()["instances"]), 0)
        remaining = self.engine.list_backups()["backups"]
        self.assertEqual(len(remaining), 3)
        self.assertTrue(all(not b["instance_exists"] for b in remaining))
        with self.assertRaises(ApiError) as ctx:
            self.engine.restore_backup(backup["filename"])
        self.assertEqual(ctx.exception.code, "instance_missing")
        for item in remaining:
            self.engine.delete_backup(item["filename"])
        self.assertEqual(self.engine.list_backups()["count"], 0)

    def test_delete_without_backup(self) -> None:
        a = self.engine.create_instance("Jetable")
        self.engine.start_instance(a["id"], open_ui=False)
        with self.assertRaises(ApiError) as ctx:
            self.engine.delete_instance(a["id"])
        self.assertEqual(ctx.exception.code, "instance_active")
        self.engine.stop_instance(a["id"])
        result = self.engine.delete_instance(a["id"], backup=False)
        self.assertIsNone(result["backup"])
        self.assertEqual(self.engine.list_backups()["count"], 0)

    # --------------------------------------------------------- applications
    def test_apps_list_install_launch_remove(self) -> None:
        a = self.engine.create_instance("Gaming")
        stopped = self.engine.apps_list(a["id"])
        self.assertFalse(stopped["running"])
        apk = self.h.tmp / "upload-test.apk"
        apk.write_bytes(b"PK\x03\x04fake-apk-content")
        with self.assertRaises(ApiError) as ctx:
            self.engine.install_apk(a["id"], apk)
        self.assertEqual(ctx.exception.code, "not_running")
        self.assertFalse(apk.exists())

        self.engine.start_instance(a["id"], open_ui=False)
        apps = self.engine.apps_list(a["id"])
        self.assertTrue(apps["running"])
        self.assertIn("com.android.settings", [app["package"] for app in apps["apps"]])
        self.assertGreaterEqual(len(apps["apps"]), 3)

        apk.write_bytes(b"PK\x03\x04fake-apk-content")
        installed = self.engine.install_apk(a["id"], apk, original_name="Jeu Démo.apk")
        self.assertTrue(installed["installed"])
        packages = [app["package"] for app in installed["apps"]]
        new_packages = [pkg for pkg in packages if pkg.startswith("org.polydroid.demo.")]
        self.assertEqual(len(new_packages), 1, packages)
        new_package = new_packages[0]
        self.assertEqual(self.engine.overview()["instances"][0]["apps_count"], len(installed["apps"]))

        launched = self.engine.launch_app(a["id"], new_package)
        self.assertEqual(launched["launched"], new_package)
        self.assertIn(new_package, (self.h.fake_state / "launches.log").read_text())
        with self.assertRaises(ApiError):
            self.engine.launch_app(a["id"], "../evil")

        bad = self.h.tmp / "bad.apk"
        bad.write_bytes(b"not an apk")
        with self.assertRaises(ApiError) as ctx:
            self.engine.install_apk(a["id"], bad)
        self.assertEqual(ctx.exception.code, "invalid_apk")
        self.assertFalse(bad.exists())

        removed = self.engine.remove_app(a["id"], new_package)
        self.assertNotIn(new_package, [app["package"] for app in removed["apps"]])

        self.engine.stop_instance(a["id"])
        with self.assertRaises(ApiError) as ctx:
            self.engine.launch_app(a["id"], "com.android.settings")
        self.assertEqual(ctx.exception.code, "not_running")

    # -------------------------------------------------- cas externes / erreurs
    def test_external_session_blocks_and_can_be_stopped(self) -> None:
        a = self.engine.create_instance("Gaming")
        self.h.fake_state.mkdir(parents=True, exist_ok=True)
        (self.h.fake_state / "session.json").write_text(json.dumps({
            "running": True, "pid": 999999, "xdg": "/tmp/external", "apps": [],
        }), encoding="utf-8")
        overview = self.engine.overview()
        self.assertTrue(overview["runtime"]["session"]["external"])
        self.assertTrue(overview["active"]["external"])
        info = self._overview_instance(a["id"])
        self.assertFalse(info["can_start"])
        self.assertIn("extérieure", info["blocked_reason"])
        with self.assertRaises(ApiError) as ctx:
            self.engine.start_instance(a["id"], open_ui=False)
        self.assertEqual(ctx.exception.code, "external_session")
        with self.assertRaises(ApiError) as ctx:
            self.engine.stop_instance(a["id"])
        self.assertEqual(ctx.exception.code, "external_session")
        self.assertEqual(read_dnd(self.h), "off")
        self.engine.stop_external()
        overview = self.engine.overview()
        self.assertFalse(overview["runtime"]["session"]["running"])
        self.assertIsNone(overview["active"])
        self.assertFalse((self.h.fake_state / "session.json").exists())

    def test_session_stopped_outside_is_reconciled(self) -> None:
        a = self.engine.create_instance("Gaming")
        self.engine.start_instance(a["id"], open_ui=False)
        self.assertEqual(read_dnd(self.h), "on")
        (self.h.fake_state / "session.json").unlink()
        overview = self.engine.overview()
        self.assertIsNone(overview["active"])
        self.assertEqual(read_dnd(self.h), "off")
        self.assertFalse((self.h.helper_state / "runtime.json").exists())
        info = next(i for i in overview["instances"] if i["id"] == a["id"])
        self.assertEqual(info["status"], "stopped")
        self.assertIsNotNone(info["last_stopped_at"])

    def test_start_failure_rolls_back_dnd_and_helper(self) -> None:
        a = self.engine.create_instance("Gaming")
        self.h.runtime.start_timeout = 0.7
        os.environ["FAKE_WAYDROID_FAIL_START"] = "1"
        try:
            with self.assertRaises(ApiError) as ctx:
                self.engine.start_instance(a["id"], open_ui=False)
        finally:
            os.environ.pop("FAKE_WAYDROID_FAIL_START", None)
            self.h.runtime.start_timeout = 4.0
        self.assertEqual(ctx.exception.code, "start_failed")
        self.assertEqual(read_dnd(self.h), "off")
        self.assertFalse((self.h.helper_state / "runtime.json").exists())
        self.assertNotIn("polydroid identity", (self.h.waydroid_dir / "waydroid_base.prop").read_text())
        overview = self.engine.overview()
        self.assertIsNone(overview["active"])
        info = next(i for i in overview["instances"] if i["id"] == a["id"])
        self.assertEqual(info["status"], "stopped")
        self.assertTrue(info["last_error"])

    def test_manual_dnd_toggle(self) -> None:
        result = self.engine.set_dnd(True)
        self.assertEqual(result["dnd"], "on")
        self.assertEqual(read_dnd(self.h), "on")
        self.assertEqual(self.engine.overview()["runtime"]["omarchy"]["dnd"], "on")
        self.engine.set_dnd(False)
        self.assertEqual(read_dnd(self.h), "off")
        with self.assertRaises(ApiError):
            self.engine.set_dnd("oui")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
