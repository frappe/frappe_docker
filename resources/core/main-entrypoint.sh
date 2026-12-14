#!/bin/bash
set -e

umask 0002

ASSETS_PATH="/home/frappe/frappe-bench/sites/assets"
BAKED_PATH="/home/frappe/frappe-bench/assets"

echo "Linking fresh assets to volume..."
rm -rf "$ASSETS_PATH"
mkdir -p "$(dirname "$ASSETS_PATH")"
ln -s "$BAKED_PATH" "$ASSETS_PATH"

# Check the framework's actual callback before starting Socket.IO. Older
# releases and unmigrated sites can silently fall back to the public origin.
if [[ ${1##*/} == node && ${2:-} -ef apps/frappe/socketio.js ]]; then
  "$1" -e '
    const { get_url } = require("./apps/frappe/realtime/utils");
    const { webserver_host: host, webserver_port: port } = require("./apps/frappe/node_utils").get_conf();
    const address = host + ":" + port;
    const socket = { request: { headers: { origin: "https://example.invalid" } } };
    if (!host || !/^(?:[\w.-]+|\[[a-f\d:.]+\])$/i.test(host) || !Number(port) ||
        (process.env.BACKEND && process.env.BACKEND !== address) ||
        get_url(socket, "/") !== new URL("http://" + address).href) {
      throw new Error("Socket.IO requires Frappe v16.53.0+ and webserver_host and webserver_port matching the internal backend. " +
                      "Run the updated configurator first.");
    }
  '
fi

exec "$@"
