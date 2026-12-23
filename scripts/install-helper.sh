#!/usr/bin/env bash
# Installe l'assistant privilégié PolyDroid (à lancer manuellement avec sudo).
# Usage : sudo ./scripts/install-helper.sh
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Ce script doit être lancé avec sudo : sudo $0" >&2
  exit 1
fi

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OWNER_UID="${SUDO_UID:-${PKEXEC_UID:-}}"
if [[ -z "${OWNER_UID}" || "${OWNER_UID}" == "0" ]]; then
  echo "Impossible de déterminer l'utilisateur appelant (SUDO_UID/PKEXEC_UID)." >&2
  exit 1
fi

if [[ ! -f "${ROOT_DIR}/polydroid/helperd.py" ]]; then
  echo "Fichier source introuvable : ${ROOT_DIR}/polydroid/helperd.py" >&2
  exit 1
fi

install -d -m 0755 /usr/local/libexec/polydroid
install -m 0755 -o root -g root "${ROOT_DIR}/polydroid/helperd.py" /usr/local/libexec/polydroid/helperd.py

install -d -m 0755 /etc/polydroid
printf '%s\n' "${OWNER_UID}" > /etc/polydroid/owner
chown root:root /etc/polydroid/owner
chmod 0644 /etc/polydroid/owner

install -d -m 0755 /usr/local/share/doc/polydroid
if [[ -f "${ROOT_DIR}/docs/LIMITES-WAYDROID.md" ]]; then
  install -m 0644 -o root -g root "${ROOT_DIR}/docs/LIMITES-WAYDROID.md" /usr/local/share/doc/polydroid/LIMITES-WAYDROID.md
fi

install -m 0644 -o root -g root "${ROOT_DIR}/packaging/polydroid-helper.service" /etc/systemd/system/polydroid-helper.service
systemctl daemon-reload
systemctl enable --now polydroid-helper.service

for _ in $(seq 1 20); do
  [[ -S /run/polydroid/helper.sock ]] && break
  sleep 0.2
done

if [[ -S /run/polydroid/helper.sock ]]; then
  echo "✓ Assistant privilégié PolyDroid installé et actif (/run/polydroid/helper.sock)."
  echo "  Propriétaire autorisé : UID ${OWNER_UID}"
else
  echo "L'assistant est installé mais la socket n'est pas apparue. Vérifiez : systemctl status polydroid-helper" >&2
  exit 1
fi
