"""Apply per-user settings through Waydroid's IPlatform, without an ADB root shell."""

from pathlib import Path
import sys
from types import SimpleNamespace


def apply(platform):
    # Write first. Some gbinder versions crash when reading an unset string.
    # id.waydro.waydroid.Platform.SETTINGS_SECURE
    for key, value in (("autofill_service", ""), ("backup_auto_restore", "0")):
        platform.settingsPutString(0, key, value)
        if platform.settingsGetString(0, key) != value:
            raise RuntimeError("Réglage Android non confirmé : " + key)


def main():
    sys.path.insert(0, "/usr/lib/waydroid")
    from tools.interfaces import IPlatform
    from tools.helpers.ipc import DBusContainerService

    manager = DBusContainerService()
    session = manager.GetSession()
    if (
        not session.get("waydroid_data")
        or Path(session.get("waydroid_data", "")).resolve()
        != Path(sys.argv[1]).resolve()
    ):
        raise RuntimeError("Session Android différente")
    frozen = session["state"] == "FROZEN"
    if frozen:
        manager.Unfreeze()
    try:
        platform = IPlatform.get_service(
            SimpleNamespace(config="/var/lib/waydroid/waydroid.cfg")
        )
        if not platform:
            raise RuntimeError("Interface Android indisponible")
        apply(platform)
    finally:
        if frozen:
            manager.Freeze()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.exit(str(exc))
