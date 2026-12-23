#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
bin="$HOME/.local/bin"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$bin" "$apps"
printf '#!/usr/bin/env bash\nexec %q "$@"\n' "$root/scripts/run.sh" >"$bin/polydroid"
chmod 755 "$bin/polydroid"
cat >"$apps/polydroid.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=PolyDroid
Comment=Sessions, applications et macros Android pour Waydroid
Exec="$bin/polydroid"
Icon=$root/web/favicon.svg
Terminal=false
Categories=Utility;
Keywords=Waydroid;Android;Macros;
StartupWMClass=PolyDroid
DESKTOP
if command -v update-desktop-database >/dev/null; then update-desktop-database "$apps"; fi
