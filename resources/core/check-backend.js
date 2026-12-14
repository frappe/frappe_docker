function backendUrl(address) {
  const match = /^(.+):[1-9]\d{0,4}$/.exec(address);
  if (!match) return null;

  // The URL parser checks the port range and IPv6 syntax.
  const url = URL.parse(`http://${address}`);
  if (!url) return null;

  const host = match[1];
  if (/^\[[a-f\d:.]+\]$/i.test(host)) return url;

  // Bench treats these hostnames as booleans or a request to delete the key.
  if (["true", "false", "None"].includes(host)) return null;

  // Reject ambiguous numeric hosts that Node would rewrite as IPv4 addresses.
  if (url.hostname !== host.toLowerCase()) return null;
  const labels = host.replace(/\.$/, "").split(".");
  const valid = labels.every((label) => /^\w(?:[\w-]{0,61}\w)?$/.test(label));
  return valid ? url : null;
}

function checkRealtime() {
  const { resolve } = require("node:path");
  const { get_conf } = require(resolve("apps/frappe/node_utils"));
  const { webserver_host: host, webserver_port: port } = get_conf();
  if (typeof host !== "string" || !["number", "string"].includes(typeof port)) {
    return false;
  }

  const address = `${host}:${port}`;
  const url = backendUrl(address);
  if (!url || (process.env.BACKEND && process.env.BACKEND !== address)) {
    return false;
  }

  // Older releases may ignore the settings. Check the actual resolver offline.
  const { get_url } = require(resolve("apps/frappe/realtime/utils"));
  const socket = {
    request: { headers: { origin: "https://example.invalid" } },
  };
  return get_url(socket, "/") === url.href;
}

if (process.argv[2] === "--realtime") {
  if (!checkRealtime()) {
    console.error(
      "Socket.IO requires Frappe v16.53.0+ and valid webserver_host and webserver_port settings matching the internal backend. Run the updated configurator first.",
    );
    process.exitCode = 1;
  }
} else if (!backendUrl(process.env.BACKEND)) {
  console.error(
    "BACKEND requires a host and a port from 1 to 65535 without leading zeros",
  );
  process.exitCode = 1;
}
