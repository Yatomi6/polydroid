"""Fixtures partagées pour les tests PolyDroid (sans root, sans vrai Waydroid)."""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polydroid.engine import ApiError, Engine
from polydroid.helper_client import HelperClient
from polydroid.helperd import HelperDaemon
from polydroid.omarchy import OmarchyDND
from polydroid.runtime import WaydroidRuntime

ROOT = Path(__file__).resolve().parent.parent
FAKE_WAYDROID = ROOT / "tests" / "fake_waydroid.py"
FAKE_OMARCHY = ROOT / "tests" / "fake_omarchy_shell.py"

SAMPLE_BASE_PROP = """sys.use_memfd=true
ro.adb.secure=1
ro.debuggable=0
ro.hardware.gralloc=gbm
ro.hardware.egl=mesa
ro.hardware.camera=v4l2
ro.opengles.version=196610
waydroid.tools_version=1.6.3
ro.vndk.lite=true
ro.product.cpu.abilist=x86_64
"""

SAMPLE_LXC_CONFIG = """# Waydroid LXC Config

lxc.rootfs.path = /var/lib/waydroid/rootfs
lxc.arch = x86_64
lxc.autodev = 0

lxc.console.path = none
lxc.include = /var/lib/waydroid/lxc/waydroid/config_nodes
lxc.include = /var/lib/waydroid/lxc/waydroid/config_session

lxc.uts.name = waydroid

lxc.apparmor.profile = unconfined
lxc.seccomp.profile = /var/lib/waydroid/lxc/waydroid/waydroid.seccomp

lxc.no_new_privs = 1

lxc.init.cmd = /init

lxc.net.0.type = veth
lxc.net.0.flags = up
lxc.net.0.link = waydroid0
lxc.net.0.name = eth0
lxc.net.0.hwaddr = 00:16:3e:f9:d3:03
lxc.net.0.mtu = 1500

lxc.pty.max = 10
lxc.seccomp.allow_nesting = 1
"""

SAMPLE_SSAID_XML = """<?xml version='1.0' encoding='utf-8' standalone='yes' ?>
<settings version="-1">
  <setting id="0" name="userkey" value="ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789" package="android" defaultValue="ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789" defaultSysSet="true" tag="null" />
  <setting id="5" name="10100" value="ABCD1234ABCD1234" package="com.example.chat" defaultValue="ABCD1234ABCD1234" defaultSysSet="false" tag="null" />
  <setting id="6" name="10101" value="0123456789abcdef" package="com.google.android.gms" defaultValue="0123456789abcdef" defaultSysSet="false" tag="null" />
</settings>
"""


def make_waydroid_fixture(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "waydroid_base.prop").write_text(SAMPLE_BASE_PROP, encoding="utf-8")
    lxc_dir = root / "lxc" / "waydroid"
    lxc_dir.mkdir(parents=True, exist_ok=True)
    (lxc_dir / "config").write_text(SAMPLE_LXC_CONFIG, encoding="utf-8")
    (root / "waydroid.cfg").write_text("[waydroid]\nvendor_type = MAINLINE\n", encoding="utf-8")
    images = root / "images"
    images.mkdir(exist_ok=True)
    (images / "system.img").write_bytes(b"fake-system")
    (images / "vendor.img").write_bytes(b"fake-vendor")
    return root


class HelperThread:
    def __init__(self, root: Path, waydroid_dir: Path):
        self.socket = root / "helper.sock"
        self.owner = root / "owner"
        self.owner.write_text(f"{os.getuid()}\n", encoding="utf-8")
        self.daemon = HelperDaemon(
            socket_path=str(self.socket),
            waydroid_dir=str(waydroid_dir),
            state_dir=str(root / "helper-state"),
            owner_file=str(self.owner),
            skip_lxc_check=True,
        )
        self.thread = threading.Thread(target=self.daemon.serve, daemon=True)

    def start(self) -> None:
        self.thread.start()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if self.socket.exists():
                return
            time.sleep(0.02)
        raise RuntimeError("La socket de l'assistant de test n'est pas apparue")

    def stop(self) -> None:
        self.daemon.stop()
        self.thread.join(timeout=3)


@contextlib.contextmanager
def engine_harness():
    tmp = Path(tempfile.mkdtemp(prefix="polydroid-test-"))
    waydroid_dir = make_waydroid_fixture(tmp / "waydroid")
    helper = HelperThread(tmp, waydroid_dir)
    env = {
        "FAKE_WAYDROID_STATE": str(tmp / "fake-waydroid"),
        "FAKE_OMARCHY_STATE": str(tmp / "fake-dnd"),
        "FAKE_WAYDROID_DELAY": "0.02",
        "FAKE_WAYDROID_VERSION": "1.6.3",
        "POLYDROID_START_TIMEOUT": "4",
    }
    patcher = patch.dict(os.environ, env)
    patcher.start()
    helper.start()
    try:
        runtime = WaydroidRuntime(bin_path=str(FAKE_WAYDROID), workdir=waydroid_dir, start_timeout=4.0)
        dnd = OmarchyDND(shell_bin=str(FAKE_OMARCHY))
        client = HelperClient(socket_path=str(helper.socket))
        home = tmp / "home"
        engine = Engine(home=home, runtime=runtime, dnd=dnd, helper=client)
        harness = SimpleNamespace(
            tmp=tmp,
            home=home,
            waydroid_dir=waydroid_dir,
            helper_state=tmp / "helper-state",
            helper_socket=helper.socket,
            fake_state=tmp / "fake-waydroid",
            fake_dnd_state=tmp / "fake-dnd",
            engine=engine,
            runtime=runtime,
            dnd=dnd,
            helper=client,
        )
        try:
            yield harness
        finally:
            with contextlib.suppress(ApiError, Exception):
                overview = engine.overview()
                if overview.get("active"):
                    if overview["active"].get("external"):
                        engine.stop_external()
                    else:
                        engine.stop_instance(overview["active"]["instance_id"])
    finally:
        helper.stop()
        patcher.stop()
        shutil.rmtree(tmp, ignore_errors=True)


def read_dnd(harness: SimpleNamespace) -> str:
    try:
        return harness.fake_dnd_state.read_text(encoding="utf-8").strip() or "off"
    except OSError:
        return "off"


def write_dnd(harness: SimpleNamespace, value: str) -> None:
    harness.fake_dnd_state.write_text(value, encoding="utf-8")


def wait_until(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.03)
    return bool(predicate())
