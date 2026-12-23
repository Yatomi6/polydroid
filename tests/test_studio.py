import os
import subprocess
import sys
import threading
import unittest
import zipfile
from unittest.mock import patch
from polydroid import studio
from polydroid.engine import ApiError
from tests.support import engine_harness
from scripts.boot_profile import properties


class StudioTest(unittest.TestCase):
    def test_device(self):
        pixel = dict(
            model="Pixel 8",
            brand="google",
            manufacturer="Google",
            device="shiba",
            product="shiba",
        )
        self.assertIn("ro.product.model=Pixel 8", properties(pixel))
        with self.assertRaises(ValueError):
            properties(dict(pixel, model="x\ny=1"))
        with self.assertRaises(ApiError):
            studio.validate({"os": "VANILLA"}, {"last_started_at": "date"})

    def test_commands(self):
        self.assertEqual(
            studio.command(dict(type="tap", x=2, y=15)), ["input", "tap", "2", "15"]
        )
        self.assertEqual(
            studio.command(dict(type="hold", x=8, y=5, ms=200)),
            ["input", "swipe", "8", "5", "8", "5", "200"],
        )
        self.assertEqual(studio.command(dict(type="wait", ms=300)), 0.3)
        for step in (
            dict(type="key", key="ENTER;id"),
            dict(type="tap", x=-3, y=0),
            dict(type="wait", ms=-1),
        ):
            with self.assertRaises(ApiError):
                studio.command(step)

    def test_profiles_and_queue(self):
        with engine_harness() as h:
            e = h.engine
            a = e.create_instance("A", profile={"clipboard": True})["id"]
            b = e.create_instance("B")["id"]
            path = e.new_upload_path(a)
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("AndroidManifest.xml", b"fixture")
            self.assertEqual(
                studio.handle(e, a, "queue", {"name": "test.apk"}, path)["pending"],
                ["test.apk"],
            )
            self.assertEqual(
                studio.handle(e, b, "read", {}), dict(pending=[], profile={})
            )
            with patch.object(
                e.runtime, "app_install", return_value=(True, "")
            ) as install:
                self.assertEqual(studio.provision(e, e._load_meta(a)), [])
                self.assertEqual(install.call_args.args[0], e._xdg_dir(a))
            self.assertEqual(studio.handle(e, a, "read", {})["pending"], [])
            with self.assertRaises(ApiError):
                studio.handle(e, a, "play", {"index": 0})

    def test_cancel(self):
        with (
            engine_harness() as h,
            patch.object(studio, "connect", return_value=["adb"]),
            patch.object(studio, "adb_run") as call,
        ):
            signal = threading.Event()
            call.side_effect = lambda *a: signal.set()
            meta = h.engine.create_instance("Macro")
            m = dict(
                repeat=2,
                steps=[dict(type="key", key="ENTER"), dict(type="wait", ms=4000)],
            )
            result = []
            t = threading.Thread(
                target=lambda: result.append(studio.play(h.engine, meta, m))
            )
            t.start()
            self.assertTrue(signal.wait(2))
            studio.handle(h.engine, meta["id"], "cancel", {})
            t.join(1)
            self.assertEqual(result, [{"stopped": True}])
            call.assert_called_once_with(
                ["adb"], "shell", "input", "keyevent", "KEYCODE_ENTER"
            )

    def test_clipboard(self):
        for value in ("yes", "no"):
            env = {
                **os.environ,
                "POLYDROID_CLIPBOARD": value,
                "PYTHONPATH": str(studio.ROOT / "scripts/clipboard"),
            }
            p = subprocess.run(
                [sys.executable, "-c", "import pyclip"], env=env, capture_output=True
            )
            self.assertEqual(p.returncode == 0, value == "yes")
