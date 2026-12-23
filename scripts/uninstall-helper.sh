#!/usr/bin/env bash
# Désinstalle l'assistant privilégié PolyDroid (à lancer manuellement avec sudo).
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Ce script doit être lancé avec sudo : sudo $0" >&2
  exit 1
fi

# Refuse de modifier les fichiers Waydroid si une session est encore active.
if [[ -f /var/lib/waydroid/lxc/waydroid/config ]]; then
  LXC_INFO="${POLYDROID_LXC_INFO:-}"
  if [[ -z "${LXC_INFO}" ]]; then
    if command -v lxc-info >/dev/null 2>&1; then
      LXC_INFO="$(command -v lxc-info)"
    elif [[ -x /usr/bin/lxc-info ]]; then
      LXC_INFO=/usr/bin/lxc-info
    fi
  fi
  if [[ -z "${LXC_INFO}" ]]; then
    echo "Refus : impossible de vérifier l'état du conteneur Waydroid (lxc-info introuvable)." >&2
    exit 1
  fi
  CONTAINER_STATE="$("${LXC_INFO}" -P /var/lib/waydroid/lxc -n waydroid -sH 2>/dev/null | tr -d '[:space:]' | tr '[:lower:]' '[:upper:]' || true)"
  if [[ "${CONTAINER_STATE}" != "STOPPED" ]]; then
    echo "Refus : le conteneur Waydroid n'est pas arrêté (état : ${CONTAINER_STATE:-inconnu})." >&2
    echo "Arrêtez la session (waydroid session stop) puis relancez la désinstallation." >&2
    exit 1
  fi
fi

systemctl disable --now polydroid-helper.service 2>/dev/null || true
rm -f /etc/systemd/system/polydroid-helper.service
systemctl daemon-reload

# Remet le runtime Waydroid dans son état d'origine si une identité était appliquée.
if [[ -f /var/lib/polydroid/runtime.json && -f /usr/local/libexec/polydroid/helperd.py ]]; then
  /usr/bin/python3 -I - <<'PY'
import importlib.util
spec = importlib.util.spec_from_file_location("polydroid_helperd", "/usr/local/libexec/polydroid/helperd.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.reset_files("/var/lib/waydroid", "/var/lib/polydroid")
print("Identité Waydroid d'origine restaurée.")
PY
fi

rm -f /usr/local/libexec/polydroid/helperd.py
rmdir /usr/local/libexec/polydroid 2>/dev/null || true
rm -rf /var/lib/polydroid
rm -rf /etc/polydroid
rm -rf /usr/local/share/doc/polydroid
echo "✓ Assistant privilégié PolyDroid désinstallé."
