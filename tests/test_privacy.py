import subprocess
import sys
import unittest
from unittest.mock import patch, Mock

from polydroid import admin, studio
from polydroid.engine import ApiError
from scripts.guest_privacy import apply
from tests.support import engine_harness, ROOT


class PrivacyTests(unittest.TestCase):
    def test_refuse_redirect(self):
        with engine_harness() as h:
            e = h.engine
            a, b = [e.create_instance(name)["id"] for name in ("Alpha", "Beta")]
            studio.check_storage(e, a)
            path = e._data_dir(a)
            if path.exists():
                path.rmdir()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(e._data_dir(b))
            with self.assertRaises(ApiError):
                studio.check_storage(e, a)

    def test_android(self):
        android = Mock()
        android.settingsGetString.side_effect = ["", "0", "other"]
        apply(android)
        android.settingsPutString.assert_any_call(0, "autofill_service", "")
        android.settingsPutString.assert_any_call(0, "backup_auto_restore", "0")
        with self.assertRaises(RuntimeError):
            apply(android)

    def test_admin_protocol(self):
        program = f"""
import contextlib,sys
sys.path.insert(0,{str(ROOT)!r})
from scripts.session_admin import serve
@contextlib.contextmanager
def boot(profile):
    yield
def limits(profile):
    print(profile['kind'])
serve(boot,limits)
"""
        session = admin.Admin()
        self.addCleanup(session.close)
        real = subprocess.Popen
        with patch.object(
            admin.subprocess,
            "Popen",
            side_effect=lambda args, **kw: real(
                [sys.executable, "-I", "-c", program], **kw
            ),
        ) as launch:
            with session.request("boot", {}):
                pass
            for kind in ("resources", "network"):
                with session.request("limits", dict(kind=kind)) as result:
                    self.assertEqual(result["text"], kind + "\n")
            self.assertTrue(session.active())
            self.assertEqual(launch.call_count, 1)
            session.close()
            self.assertFalse(session.active())
            with self.assertRaises(RuntimeError):
                with session.request("unknown", {}):
                    pass
            self.assertEqual(launch.call_count, 2)
            self.assertFalse(session.active())
