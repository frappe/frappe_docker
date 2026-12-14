#!/bin/bash
set -e

umask 0002

ASSETS_PATH="/home/frappe/frappe-bench/sites/assets"
BAKED_PATH="/home/frappe/frappe-bench/assets"

echo "Linking fresh assets to volume..."
rm -rf "$ASSETS_PATH"
mkdir -p "$(dirname "$ASSETS_PATH")"
ln -s "$BAKED_PATH" "$ASSETS_PATH"

# Compose and Helm both run this command, including older deployment files.
# Load the callback settings before Frappe reads its configuration.
if [[ ${1##*/} == node && ${2:-} -ef apps/frappe/socketio.js ]]; then
  set -- "$1" --require /usr/local/lib/frappe-realtime.cjs "${@:2}"
fi

exec "$@"
