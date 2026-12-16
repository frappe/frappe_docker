// Loaded only for the image's Socket.IO command. Never use a request header
// to choose where Frappe sends authenticated callbacks.
const fs = require("node:fs");
const path = require("node:path");

// A Kubernetes namespace may contain several releases. A generic service
// called "backend" there can belong to a different application.
if (process.env.KUBERNETES_SERVICE_HOST && !process.env.BACKEND) {
  throw new Error("Set BACKEND to this release's Gunicorn Service and port");
}
const address = process.env.BACKEND ?? "backend:8000";
const match = /^(.*):([1-9]\d{0,4})$/.exec(address);
if (!match || Number(match[2]) > 65535) {
  throw new Error(
    "Set BACKEND to a host and port from 1 to 65535 without leading zeros",
  );
}
const host = match[1];
const backend = new URL(`http://${address}`);
// URL validates bracketed IPv6. Reject numeric shorthands like 127.1 that
// Node would silently turn into a different address than the configured one.
if (!/^\[[a-f\d:.]+\]$/i.test(host)) {
  const labels = host.replace(/\.$/, "").split(".");
  if (
    backend.hostname !== host.toLowerCase() ||
    !labels.every((label) => /^\w(?:[\w-]{0,61}\w)?$/.test(label))
  ) {
    throw new Error("Set BACKEND to a valid internal hostname or IP and port");
  }
}

// Node reads config.json and then sites/common_site_config.json below
// FRAPPE_BENCH_ROOT. Isolate both from Python's public URL generation on v15.
const root = process.env.FRAPPE_BENCH_ROOT || process.cwd();
function readConfig(file) {
  const name = path.join(root, file);
  return fs.existsSync(name) ? JSON.parse(fs.readFileSync(name, "utf8")) : {};
}
const config = {
  ...readConfig("config.json"),
  ...readConfig("sites/common_site_config.json"),
  webserver_host: backend.hostname,
  webserver_port: Number(backend.port || 80),
};

const directory = path.resolve(".realtime");
fs.mkdirSync(directory, { recursive: true, mode: 0o700 });
fs.writeFileSync(path.join(directory, "config.json"), JSON.stringify(config), {
  mode: 0o600,
});
process.env.FRAPPE_BENCH_ROOT = directory;

// Earlier Frappe releases ignore the callback settings. Fail closed if the
// installed framework would still use Origin, without making a network request.
const { get_url } = require(path.resolve("apps/frappe/realtime/utils"));
const socket = { request: { headers: { origin: "https://example.invalid" } } };
if (get_url(socket, "/") !== backend.href) {
  throw new Error("Internal Socket.IO callbacks require Frappe v15.124.0+");
}
