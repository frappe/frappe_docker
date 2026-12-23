#!/bin/bash
set -e

umask 0002

ASSETS_PATH="/home/frappe/frappe-bench/sites/assets"
BAKED_PATH="/home/frappe/frappe-bench/assets"

echo "Linking fresh assets to volume..."
rm -rf "$ASSETS_PATH"
mkdir -p "$(dirname "$ASSETS_PATH")"
ln -s "$BAKED_PATH" "$ASSETS_PATH"

if [[ ${1##*/} == node && ${2:-} -ef apps/frappe/socketio.js ]]; then
  "$1" /usr/local/lib/check-backend.js --realtime
fi

exec "$@"
