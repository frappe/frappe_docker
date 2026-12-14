---
title: Upgrade Socket.IO deployments
---

# Upgrade Socket.IO deployments

**Multi-bench deployments must update the network configuration before
starting the new websocket image.** On the old shared MariaDB network,
`backend` can resolve to another bench. Realtime authentication sends
session credentials to that address. Follow the [rollout order](#deploy-and-verify)
even if you usually upgrade only the image.

## Configure the internal backend

Use Frappe **v16.53.0 or later on v16** and the updated nginx template.
Check the framework version with `bench version` inside the image. Rebuild
custom and layered images from this checkout. The layered build copies the
nginx configuration over the versions in the base image. For v15 use the
`version-15` deployment instructions. A shared `webserver_port` can change
public links on v15 and in v16 developer mode.

Use the updated image for the configurator too. It includes
`/usr/local/lib/check-backend.js`, which validates `BACKEND` before the
configurator writes `webserver_host` and `webserver_port` to
`sites/common_site_config.json`. The standard Socket.IO server reads both
at startup to check sessions with Gunicorn. Keep the image entrypoint and
the usual Node command. Before starting Socket.IO, the entrypoint validates
the saved host and port using the same rules as Compose, even when Helm or
a manual installation supplies them. It checks Frappe's callback URL
without making a request and stops startup if the settings are missing,
invalid or ignored.

**Updating the image alone is insufficient.** Regenerate the Compose file,
run the configurator and recreate the websocket service. For an installation
without a configurator, run these commands from the bench directory on the
shared sites volume before restarting Socket.IO. Use the actual internal
HTTP service and port for this bench.

```sh
bench set-config -g webserver_host backend
bench set-config -gp webserver_port 8000
```

The standard `compose.yaml` passes `BACKEND` (default `backend:8000`) to
the configurator, frontend and websocket. Set it once in the project
environment. Use a trusted host on this bench's network and a decimal
port from 1 to 65535 without leading zeros. For IPv6, put the address in
brackets, for example `[fd00::10]:8000`. Keep Gunicorn and Socket.IO private.

After the initial upgrade, change `BACKEND` and run
`docker compose up -d frontend` with the same project and overrides.
Compose reruns the configurator and recreates the websocket service so
it reads the new settings. Using `--no-deps` skips those steps. If you
deploy saved Compose YAML, regenerate it first. The configurator rejects
invalid addresses before writing settings. When `BACKEND` is set, the
websocket service refuses to start if the shared address differs.

### Helm

Docker images can ship before the chart. Check the rendered bench
configuration Job before restarting pods. It must set both keys to match
the nginx Deployment's `BACKEND`. For example, for
`accounts-gunicorn:8765`, use `accounts-gunicorn` and `8765` in the
commands above. If you have an older chart, a disabled Job or custom
configuration arguments, run those commands in an existing backend pod
with the shared sites volume mounted. The Socket.IO pod can omit `BACKEND`.
If set, it must match the shared host and port. It cannot replace them.

Wait for the configuration Job to finish, then restart the Socket.IO
workload before switching frontend traffic. Repeat this step after a
service or port change. A running Socket.IO process caches its settings.

For HTTPS behind a trusted ingress, merge this setting into the existing
nginx environment.

```yaml
nginx:
  envVars:
    - name: TRUST_UPSTREAM_FORWARDED_PROTO
      value: "on"
```

Omit it for direct HTTP. Enable it only when the ingress overwrites
forwarding headers and access to nginx is restricted to trusted callers.
If you supply a custom nginx configuration, apply the same origin checks.

## Check the proxy

Allow only the intended public hostnames at the edge. Preserve `Host`, including
any non-default public port, and pass the browser's `Origin` through unchanged.
With TLS termination, [configure trusted HTTPS forwarding](13-configure-forwarded-https.md).
The frontend checks the scheme, hostname and effective port on `/socket.io`.
DNS names are case-insensitive. Explicit default ports (HTTP 80 and HTTPS 443) and omitted default ports are equivalent.
It supplies the public origin when a same-origin polling request omits it.

If you use the [nginx-proxy override](02-nginx-proxy-acme-companion.md),
regenerate your deployment with its read-only `resources/nginx-proxy/proxy.conf`
mount. The proxy needs the original `Host` header when the published port
differs from its listener.

For a single site behind a different public name, set
`FRAPPE_SITE_NAME_HEADER` to the site directory name. For a shared frontend,
[map aliases to sites](../02-setup/07-single-server-example.md#create-custom-domain-to-existing-site).
Migrate existing `BASE_SITE` routes there, including any separately deployed
Caddy projects. Remove proxy rules that rewrite the public host.

## Deploy and verify

Use your usual Compose project name, env file and overrides throughout.
For an existing stack with a running database and Redis, use this order.

1. Regenerate saved Compose YAML **before starting the new websocket
   image**. For multi-bench, include the updated
   `overrides/compose.multi-bench.yaml` and check that `websocket` joins
   only `bench-network`. Remove any local overrides that reconnect it to
   `mariadb-network`.
2. Run `docker compose run --rm --no-deps configurator` using the updated
   image and deployment files. Wait for a successful exit. Check the two
   keys in `sites/common_site_config.json` against the internal Gunicorn address.
3. Recreate `websocket` with that configuration using
   `up -d --no-deps --force-recreate websocket`.
4. On multi-bench, verify that every address returned for `backend` belongs
   to this project's backend on the bench network. Stop the websocket
   service if the addresses do not match. For the IPv4 example in the
   [single-server setup](../02-setup/07-single-server-example.md), compare
   the first command's results with the `erpnext-one` network in the
   second command.

   ```sh
   docker compose -p erpnext-one -f ~/gitops/erpnext-one.yaml exec -T websocket getent ahostsv4 backend
   docker inspect --format '{{range $name, $network := .NetworkSettings.Networks}}{{println $name $network.IPAddress}}{{end}}' \
     "$(docker compose -p erpnext-one -f ~/gitops/erpnext-one.yaml ps -q backend)"
   ```

5. Recreate `frontend` using `up -d --no-deps --force-recreate frontend`.
   Recreate `nginx-proxy` or any separate custom-domain proxies with
   their updated overrides. Repeat the configurator and websocket steps when
   changing the shared connection settings.

Sign in through each public hostname. In the network panel check that the
Socket.IO connection joins the site namespace and receives a user notification.
A polling response alone only establishes the transport. If you see a 403,
check the hostname, port and forwarded scheme at each proxy hop.
