import threading, unittest, zipfile
from unittest.mock import patch
from tests.support import engine_harness
from polydroid import android, automation, fleet, hub, library, store, studio
from polydroid.engine import ApiError
from polydroid.util import atomic_write_json
from scripts.session_limits import rules


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        scope = engine_harness()
        self.h = scope.__enter__()
        self.addCleanup(scope.__exit__, None, None, None)
        self.e = self.h.engine
        self.i = self.e.create_instance("Base", profile={"accounts": ["test"]})["id"]

    def test_batch(self):
        fleet.save_preferences(self.e, {"defaults": {"clipMode": "import"}})
        ids = fleet.batch(self.e, dict(name="Dev", count=2))["ids"]
        self.assertEqual(len(ids), 2)
        self.assertEqual(self.e._load_meta(ids[0])["studio"]["clipMode"], "import")
        with self.assertRaises(ApiError):
            fleet.batch(self.e, dict(name="Dev", count=2))
        self.assertEqual(
            hub.dispatch(self.e, "shares", dict(id=self.i)), {"folders": []}
        )

    def test_offline_copy(self):
        src = self.e._data_dir(self.i)
        (src / "private").write_text("private")
        apk = src / "app" / "com.example-x"
        apk.mkdir(parents=True)
        for name in ["base.apk", "split.apk"]:
            (apk / name).write_bytes(b"sample")
        for mode in ("full", "apps", "template"):
            target = fleet.clone(self.e, self.i, dict(mode=mode, name=mode))["id"]
            self.assertEqual(
                (self.e._data_dir(target) / "private").exists(), mode == "full"
            )
            self.assertEqual(
                bool(list(studio.queue_path(self.e, target).glob("*.apks"))),
                mode == "apps",
            )
            self.assertEqual(
                "accounts" in self.e._load_meta(target)["studio"], mode == "full"
            )
            self.assertNotEqual(
                self.e._load_meta(target)["identity"],
                self.e._load_meta(self.i)["identity"],
            )

    def test_library(self):
        src = self.h.tmp / "downloads"
        src.mkdir()
        atomic_write_json(self.e.home / "sources.json", [str(src)])
        for name in ["first.apk", "second.apk"]:
            (src / name).write_bytes(b"test")
        (self.e.home / "analysis").mkdir()
        for f in library.scan(self.e)["files"]:
            atomic_write_json(
                self.e.home / "analysis" / (f["id"] + ".json"),
                dict(name="App", sha="same", package="com.example", code=1),
            )
        files = store.inventory(self.e)["files"]
        self.assertTrue(
            all(f["name"].endswith(".apk") and f["appName"] == "App" for f in files)
        )
        self.assertEqual(sum(f["duplicate"] for f in files), 1)

    def test_bundle(self):
        src = self.h.tmp / "parts.xapk"
        with zipfile.ZipFile(src, "w") as z:
            z.writestr("base.apk", b"fake")
            z.writestr("main.1.com.example.obb", b"fake")
        with zipfile.ZipFile(src) as z:
            self.assertEqual(len(store.bundle(z)), 2)
        with self.assertRaises(ApiError):
            android.path("/sdcard/../data")
        with self.assertRaises(ApiError):
            android.package("com.foo bar")

    def test_modules(self):
        with patch.object(
            android,
            "root",
            return_value="@@module\nfolder=demo\nname=Example\ndisabled=1\n@@module\nfolder=../bad\n",
        ):
            self.assertEqual([x["folder"] for x in android.read_modules([])], ["demo"])
        with self.assertRaises(ApiError):
            android.modules(self.e, self.i, [], "module-change", dict(action="enable"))

    def test_macro(self):
        m = dict(
            name="test",
            repeat=1,
            steps=[
                dict(type="jump", target=3),
                dict(type="wait", ms=10000),
                dict(type="breakpoint"),
            ],
        )
        studio.validate(dict(macros=[m]), {})
        self.assertEqual(
            automation.sequence(
                self.e, self.i, [], m, threading.Event(), lambda: None, studio.command
            ),
            dict(paused=True, resume=3),
        )
        m["steps"][0]["target"] = 4
        with self.assertRaises(ApiError):
            studio.validate(dict(macros=[m]), {})

    def test_net(self):
        self.assertIn("meta skuid 10234 counter reject", rules(dict(blocked=[10234])))
        with self.assertRaises(ValueError):
            rules(dict(blocked=[0]))
        self.assertNotIn("flush ruleset", rules(dict(offline=True)))

    def test_bundle_uses_file_key_and_copies_obb(self):
        src = self.h.tmp / "app.xapk"
        parts = ["base.apk", "fr.apk", "Android/obb/com.example/main.1.com.example.obb"]
        with zipfile.ZipFile(src, "w") as archive:
            for name in parts:
                archive.writestr(name, b"example")
        with (
            patch.object(store, "source_file", return_value=src) as lookup,
            patch.object(self.e, "ensure_apps_running"),
            patch.object(studio, "connect", return_value=[]),
            patch.object(store, "adb_run", return_value=b"Success") as adb,
        ):
            result = hub.dispatch(
                self.e, "bundle", dict(id=self.i, file="local", parts=parts)
            )
            lookup.assert_called_once_with(self.e, "local")
            self.assertEqual(result, dict(apks=2, obb=1))
            self.assertEqual(adb.call_args_list[0].args[1], "install-multiple")
            self.assertEqual(adb.call_args.args[-1], "/sdcard/" + parts[-1])

    def test_element_bounds(self):
        xml = b'<hierarchy><node text="OK" bounds="[10,20][50,60]" /></hierarchy>'
        with patch.object(automation, "adb_run", return_value=xml) as adb:
            self.assertTrue(automation.find([], dict(type="clickText", value="OK")))
            self.assertEqual(adb.call_args.args[-2:], ("30", "40"))

    def test_app_changes_without_confirmation(self):
        with patch.object(android, "root") as root:
            with self.assertRaises(ApiError):
                android.modules(
                    self.e, self.i, [], "module-install", dict(confirm=False)
                )
            root.assert_not_called()

    def test_signed_catalog_icon_cache(self):
        import hashlib

        data = b"\x89PNG\r\n\x1a\nexample"
        sha = hashlib.sha256(data).hexdigest()
        icon = store.icon_info(
            {"icon": {"en-US": {"name": "/app/icon=.png", "sha256": sha}}}
        )
        self.assertIsNone(
            store.icon_info({"icon": {"fr": {"name": "/../icon.png", "sha256": sha}}})
        )
        atomic_write_json(
            store.repo_path(self.e, store.OFFICIAL), {"apps": [{"icon": icon}]}
        )

        def download(url, path, limit, expected, timeout):
            self.assertEqual(expected, sha)
            path.write_bytes(data)

        with patch.object(store, "download", side_effect=download) as fetch:
            for _ in range(2):
                self.assertEqual(store.catalog_icon(self.e, sha), (data, "image/png"))
            with self.assertRaises(ApiError):
                store.catalog_icon(self.e, "0" * 64)
            fetch.assert_called_once()

    def test_strict_ram_limit(self):
        from scripts import session_limits
        from unittest.mock import Mock

        with (
            patch.object(session_limits.os, "environ", {}),
            patch.object(session_limits.subprocess, "check_output", return_value="123"),
            patch.object(
                session_limits.Path,
                "read_text",
                return_value="/instances/0123abcd/xdg/waydroid/data data ",
            ),
            patch.object(
                session_limits.subprocess,
                "run",
                return_value=Mock(returncode=0, stdout=""),
            ) as run,
            patch("builtins.print"),
        ):
            session_limits.main(
                dict(instance="0123abcd", kind="resources", cpu=0, ram=4096, hard=True)
            )
            self.assertIn(
                ["memory.max", "4294967296"],
                [call.args[0][-2:] for call in run.call_args_list],
            )

    @patch("polydroid.play.search", side_effect=OSError("offline"))
    def test_external_catalog(self, lookup):
        for query, pkg in [
            ("spotify", "com.spotify.music"),
            ("clash royale", "com.supercell.clashroyale"),
        ]:
            self.assertEqual(
                store.search(self.e, {"scope": "all", "query": query})["items"][0][
                    "package"
                ],
                pkg,
            )
            self.assertFalse(
                store.search(self.e, {"scope": "direct", "query": query})["items"]
            )
        with (
            patch.object(self.e, "ensure_apps_running"),
            patch.object(studio, "connect", return_value=[]),
            patch.object(
                android, "shell", side_effect=["package:/demo.apk", "Starting"]
            ) as shell,
        ):
            hub.dispatch(
                self.e,
                "listing",
                dict(id=self.i, shop="aurora", package="com.spotify.music"),
            )
            self.assertEqual(
                shell.call_args.args[-3:],
                ("market://details?id=com.spotify.music", "-p", "com.aurora.store"),
            )

    def test_live_play_results(self):
        from polydroid import play

        page = """<a href="/store/apps/details?id=org.demo.unlisted" aria-label="Demo"></a><div>
        <img src="https://play-lh.googleusercontent.com/pcsb/abcd=s128">
        <div>Demo &amp; Films</div><div>Studio</div><span aria-label="4,2 étoiles sur 5">4,2</span></div>
        <a href="/store/apps/details?id=org.example.other"><img src="https://example.org/bad=s64">
        <span>Other</span><span>Company</span></a>"""
        with patch.object(play, "request", return_value=page.encode()) as request:
            play.lookup.cache_clear()
            self.addCleanup(play.lookup.cache_clear)
            data = store.search(self.e, {"scope": "all", "query": "demo & films"})
            self.assertTrue(data["live"])
            self.assertEqual(data["total"], 2)
            self.assertEqual(data["items"][0]["name"], "Demo & Films")
            self.assertEqual(data["items"][0]["author"], "Studio")
            self.assertIn("4,2 ★", data["items"][0]["categories"])
            self.assertFalse(data["items"][1]["icon"])
            self.assertIn("demo+%26+films", request.call_args.args[0])
            store.search(self.e, {"scope": "direct", "query": "local"})
            self.assertEqual(request.call_count, 1)
