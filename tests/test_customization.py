import os
import unittest
from unittest.mock import patch
import zipfile
from polydroid import library, studio, wallpaper
from polydroid.engine import ApiError
from polydroid.util import atomic_write_json
from scripts.boot_profile import extra_properties, mounted
from tests.support import engine_harness


class Customization(unittest.TestCase):
    def test_temporary_config_stays_writable_for_waydroid(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from scripts import boot_profile

        with TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / "waydroid.cfg").write_text("[waydroid]\nmount_overlays = True\n")
            (base / "waydroid_base.prop").write_text("ro.test=1\n")
            real_tempdir = boot_profile.tempfile.TemporaryDirectory
            with (
                patch.object(boot_profile, "BASE", base),
                patch.object(
                    boot_profile.tempfile,
                    "TemporaryDirectory",
                    lambda **kw: real_tempdir(dir=base),
                ),
                patch.object(boot_profile.subprocess, "run") as run,
            ):
                with mounted({"os": "host", "clean": True}):
                    mount_calls = [call.args[0] for call in run.call_args_list]
                    self.assertTrue(any("--bind" in args for args in mount_calls))
                    self.assertFalse(
                        any("remount,bind,ro" in args for args in mount_calls)
                    )
                self.assertTrue(
                    any(call.args[0][0] == "umount" for call in run.call_args_list)
                )

    def test_persistent_sources(self):
        with engine_harness() as h:
            e = h.engine
            i = e.create_instance("Session")["id"]
            src = e.home / "samples"
            src.mkdir()
            apk = src / "Application.APK"
            with zipfile.ZipFile(apk, "w") as z:
                z.writestr("AndroidManifest.xml", b"fixture")
            (src / "other.apk").symlink_to(apk)
            atomic_write_json(e.home / "sources.json", [str(src)])
            listing = library.scan(e)
            self.assertEqual(len(listing["files"]), 1)
            item = listing["files"][0]
            self.assertEqual(library.use(e, i, item)["pending"], ["Application.apk"])
            self.assertTrue(apk.exists())
            apk.write_bytes(b"changed")
            with self.assertRaises(ApiError):
                library.use(e, i, item)
            library.library(e, "forget", listing["folders"][0])
            self.assertTrue(apk.exists())
            self.assertFalse(library.scan(e)["folders"])

    def test_wallpaper_selection(self):
        with engine_harness() as h:
            e = h.engine
            i = e.create_instance("Session")["id"]
            destination = e._data_dir(i) / "system/users/0/wallpaper_orig"
            global_jpg = b"\xff\xd8\xffcommon\xff\xd9"
            local_jpg = b"\xff\xd8\xffsession\xff\xd9"
            wallpaper.configure(e, None, "put", global_jpg)
            wallpaper.configure(e, i, "put", local_jpg)
            with self.assertRaises(ApiError):
                wallpaper.configure(e, i, "put", b"text")
            with patch.object(os, "getuid", return_value=1000):
                if os.stat(e.home).st_uid != 1000:
                    self.skipTest("Test des permissions UID 1000")
                wallpaper.apply(e, i, {})
                self.assertFalse(destination.exists())
                wallpaper.apply(e, i, {"wallpaper": "default"})
                self.assertEqual(destination.read_bytes(), global_jpg)
                wallpaper.apply(e, i, {"wallpaper": "session"})
                self.assertEqual(destination.read_bytes(), local_jpg)
                self.assertEqual(
                    (e._inst_dir(i) / "previous-wallpaper_orig").read_bytes(),
                    global_jpg,
                )
                destination.unlink()
                destination.symlink_to(e.home / "other")
                with self.assertRaises(ApiError):
                    wallpaper.apply(e, i, {"wallpaper": "default"})

    def test_declared_fields(self):
        self.assertIn(
            "ro.product.board=demo", extra_properties({"board": "demo"}, False)
        )
        self.assertIn("ro.dalvik.vm.native.bridge=0", extra_properties({}, True))
        self.assertEqual(extra_properties({}, False), [])
        for profile in (
            {"hardware": {"soc_model": "bad\nname"}},
            {"hardware": {"arbitrary": "value"}},
            {"root": "unknown"},
            {"os": "VANILLA", "root": "magisk"},
        ):
            with self.assertRaises(ApiError):
                studio.validate(profile, {})
        with self.assertRaises(ValueError):
            extra_properties({"board": "bad\nname"}, False)

    def test_magisk_preflight(self):
        with engine_harness() as h:
            root = h.waydroid_dir
            self.assertFalse(studio.magisk_overlay(root))
            init = root / "overlay/system/etc/init"
            (init / "magisk").mkdir(parents=True, exist_ok=True)
            (init / "magisk/magisk").touch()
            (init / "bootanim.rc").write_text("exec /sbin/magisk")
            (root / "waydroid.cfg").write_text("mount_overlays = True\n")
            self.assertTrue(studio.magisk_overlay(root))
            with patch("polydroid.studio.magisk_overlay", return_value=False):
                with self.assertRaises(ApiError), studio.boot({"root": "magisk"}):
                    self.fail("Boot should not proceed")
