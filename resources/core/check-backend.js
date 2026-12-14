// Validate both settings before the configurator writes either one.
function validBackend(address) {
  const match = /^(.+):[1-9]\d{0,4}$/.exec(address);
  if (!match) return false;

  // The URL parser checks the port range and IPv6 syntax.
  const url = URL.parse(`http://${address}`);
  if (!url) return false;

  const host = match[1];
  if (/^\[[a-f\d:.]+\]$/i.test(host)) return true;

  // Bench treats these hostnames as booleans or a request to delete the key.
  if (["true", "false", "None"].includes(host)) return false;

  // Reject ambiguous numeric hosts that Node would rewrite as IPv4 addresses.
  if (url.hostname !== host.toLowerCase()) return false;
  const labels = host.replace(/\.$/, "").split(".");
  return labels.every((label) => /^\w(?:[\w-]{0,61}\w)?$/.test(label));
}

if (!validBackend(process.env.BACKEND)) {
  console.error(
    "BACKEND requires a host and a port from 1 to 65535 without leading zeros",
  );
  process.exitCode = 1;
}
