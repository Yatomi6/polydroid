"""Use Waydroid's main display when launching an app from PolyDroid."""

import sys

sys.path.insert(0, "/usr/lib/waydroid")
import tools
from tools.actions import app_manager
from tools.interfaces import IPlatform


def launch(args):
    def perform():
        platform = IPlatform.get_service(args)
        if not platform:
            raise RuntimeError("Plateforme indisponible")
        platform.setprop("waydroid.active_apps", "Waydroid")
        platform.settingsPutString(2, "policy_control", "null*")
        platform.launchApp(args.PACKAGE)

    app_manager.maybeLaunchLater(args, perform)


app_manager.launch = launch
sys.exit(tools.main())
