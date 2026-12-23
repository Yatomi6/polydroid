"""Tests de génération et de rotation des identifiants."""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from polydroid.identity import (
    generate_identity,
    inspect_identity,
    rotate_data_identity,
    validate_identity,
)
from tests.support import SAMPLE_SSAID_XML


class IdentityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="polydroid-identity-"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_generate_identity_is_valid_and_unique(self) -> None:
        seen: set[str] = set()
        for _ in range(40):
            identity = generate_identity(seen)
            cleaned = validate_identity(identity)
            self.assertEqual(len(cleaned["seed"]), 64)
            self.assertEqual(len(cleaned["serial"]), 12)
            for key in ("veth_mac", "wifi_mac", "bt_mac"):
                mac = cleaned[key]
                self.assertEqual((int(mac[:2], 16) & 0x03), 0x02, mac)
                self.assertNotIn(mac, seen)
                seen.add(mac)
            self.assertRegex(cleaned["hostname"], r"^android-[0-9a-f]{6}$")

    def test_validate_identity_rejects_bad_values(self) -> None:
        identity = generate_identity()
        for key, bad in (
            ("veth_mac", "00:16:3e:f9:d3:03"),  # adresse globale, pas locale
            ("wifi_mac", "zz:zz:zz:zz:zz:zz"),
            ("serial", "abc"),
            ("hostname", "bad host"),
            ("model", "bad\nro.debuggable=1"),
            ("seed", "abc"),
            ("device", "Bad-Device"),
        ):
            broken = dict(identity)
            broken[key] = bad
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    validate_identity(broken)

    def _make_data(self) -> Path:
        data = self.tmp / "data"
        user_dir = data / "system" / "users" / "0"
        user_dir.mkdir(parents=True)
        (user_dir / "settings_ssaid.xml").write_text(SAMPLE_SSAID_XML, encoding="utf-8")
        db_dir = data / "data" / "com.google.android.gsf" / "databases"
        db_dir.mkdir(parents=True)
        conn = sqlite3.connect(db_dir / "gservices.db")
        conn.execute("CREATE TABLE main (name TEXT, value TEXT)")
        conn.execute("INSERT INTO main VALUES ('android_id', '4111111111111111111')")
        conn.execute("INSERT INTO main VALUES ('other', 'unchanged')")
        conn.commit()
        conn.close()
        return data

    def test_inspect_detects_files(self) -> None:
        data = self._make_data()
        live = inspect_identity(data)
        self.assertTrue(live["has_android_data"])
        self.assertEqual(live["ssaid_present_files"], 1)
        self.assertEqual(live["ssaid_app_count"], 2)
        self.assertEqual(len(live["ssaid_userkey"]), 64)
        self.assertEqual(live["gsf_id"], "4111111111111111111")

        empty = inspect_identity(self.tmp / "empty")
        self.assertFalse(empty["has_android_data"])
        self.assertIsNone(empty["gsf_id"])

    def test_rotate_changes_every_identifier(self) -> None:
        data = self._make_data()
        identity = generate_identity()
        report = rotate_data_identity(data, identity["seed"], "5123456789012345678")
        self.assertEqual(report["ssaid_files"], 1)
        self.assertEqual(report["ssaid_rows"], 3)
        self.assertTrue(report["gsf_updated"])
        self.assertEqual(report["warnings"], [])

        path = data / "system" / "users" / "0" / "settings_ssaid.xml"
        text = path.read_text(encoding="utf-8")
        self.assertIn("standalone='yes'", text)
        root = ET.parse(path).getroot()
        values: dict[str, str] = {}
        for setting in root.findall("setting"):
            key = setting.get("package", "") + ":" + setting.get("name", "")
            value = setting.get("value", "")
            self.assertEqual(value, setting.get("defaultValue"))
            values[key] = value
        self.assertRegex(values["android:userkey"], r"^[0-9A-F]{64}$")
        self.assertRegex(values["com.example.chat:10100"], r"^[0-9A-F]{16}$")
        self.assertRegex(values["com.google.android.gms:10101"], r"^[0-9A-F]{16}$")
        self.assertNotEqual(values["android:userkey"], "ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789")
        self.assertNotEqual(values["com.example.chat:10100"], "ABCD1234ABCD1234")
        self.assertNotEqual(values["com.example.chat:10100"], values["com.google.android.gms:10101"])
        # Les attributs structurels sont préservés.
        first = root.find("setting")
        self.assertEqual(first.get("id"), "0")
        self.assertEqual(first.get("defaultSysSet"), "true")

        conn = sqlite3.connect(data / "data" / "com.google.android.gsf" / "databases" / "gservices.db")
        rows = dict(conn.execute("SELECT name, value FROM main").fetchall())
        conn.close()
        self.assertEqual(rows["android_id"], "5123456789012345678")
        self.assertEqual(rows["other"], "unchanged")
        live = inspect_identity(data)
        self.assertEqual(live["gsf_id"], "5123456789012345678")
        self.assertEqual(live["ssaid_userkey"], values["android:userkey"])

    def test_rotation_is_deterministic_with_same_seed(self) -> None:
        data = self._make_data()
        seed = "ab" * 32
        rotate_data_identity(data, seed, "5111111111111111111")
        first = inspect_identity(data)
        rotate_data_identity(data, seed, "5111111111111111111")
        second = inspect_identity(data)
        self.assertEqual(first["ssaid_userkey"], second["ssaid_userkey"])
        self.assertEqual(first["gsf_id"], second["gsf_id"])
        rotate_data_identity(data, "cd" * 32, "5222222222222222222")
        third = inspect_identity(data)
        self.assertNotEqual(first["ssaid_userkey"], third["ssaid_userkey"])
        self.assertNotEqual(first["gsf_id"], third["gsf_id"])

    def test_rotation_without_android_data_is_noop(self) -> None:
        data = self.tmp / "fresh" / "data"
        data.mkdir(parents=True)
        report = rotate_data_identity(data, "ab" * 32)
        self.assertEqual(report["ssaid_rows"], 0)
        self.assertFalse(report["gsf_updated"])
        self.assertEqual(report["warnings"], [])

    def test_corrupt_files_are_reported_not_fatal(self) -> None:
        data = self.tmp / "corrupt" / "data"
        user_dir = data / "system" / "users" / "0"
        user_dir.mkdir(parents=True)
        (user_dir / "settings_ssaid.xml").write_text("<settings><broken", encoding="utf-8")
        db_dir = data / "data" / "com.google.android.gsf" / "databases"
        db_dir.mkdir(parents=True)
        (db_dir / "gservices.db").write_bytes(b"not a sqlite database")
        report = rotate_data_identity(data, "ab" * 32, "5123456789012345678")
        self.assertEqual(report["ssaid_rows"], 0)
        self.assertFalse(report["gsf_updated"])
        self.assertEqual(len(report["warnings"]), 2)


if __name__ == "__main__":
    unittest.main()
