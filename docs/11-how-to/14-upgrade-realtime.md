---
title: Upgrade Socket.IO deployments
---

# Upgrade Socket.IO deployments

**Multi-bench deployments must update the network configuration before
starting the new websocket image.** On the old shared MariaDB network,
`backend` can resolve to another bench. Realtime authentication sends
session credentials to that address. Follow the [rollout order](#deploy-and-verify)
even if you usually upgrade only the image.

## Check the runtime

Rebuild custom and layered images from this checkout to pick up the updated
nginx configuration. The layered build copies these files over the versions
in the base image. Check the Frappe framework version inside the image with
`bench version`. The internal callback requires
**Frappe v15.124.0 or later on v15**.
The updated image stops the Socket.IO process if Frappe ignores the
internal callback settings. An ERPNext tag alone does not establish the
framework version.

## Configure the internal backend

Keep the image entrypoint. It recognizes the existing
`node /home/frappe/frappe-bench/apps/frappe/socketio.js` command, so
single-bench Compose and quick-start deployments can keep their existing
command. At startup, the websocket process reads the bench settings and
uses a private configuration for callbacks. It leaves the shared settings
unchanged. A global `webserver_port` can add the internal
port to public links on v15. Review any existing global setting.

In Compose, the websocket container defaults to `BACKEND=backend:8000`. Set `BACKEND`
on **both** frontend and websocket when using another internal HTTP
endpoint. Use a trusted DNS name or IP and port. Keep Gunicorn and
Socket.IO private. In multi-bench deployments use the updated
`compose.multi-bench.yaml` so realtime resolves the backend on its own
bench network.

### Helm

Image publication runs independently of the chart release. **Before
restarting pods**, check the rendered Deployments even if you keep the
same chart and image tag. A new pod can pull a rebuilt image.

Set the Socket.IO container's `BACKEND` to the same address as nginx. When
Kubernetes supplies `KUBERNETES_SERVICE_HOST`, the websocket process requires
an explicit `BACKEND` to avoid routing to an unrelated Service. With a
trusted TLS ingress the nginx container also needs
`TRUST_UPSTREAM_FORWARDED_PROTO=on`. On chart versions without these
settings, merge the following example into the existing values. Replace
`accounts-gunicorn:8000` with the actual Gunicorn Service name and port.
Keep any additional environment entries.

```yaml
socketio:
  envVars:
    - name: BACKEND
      value: accounts-gunicorn:8000
nginx:
  envVars:
    - name: TRUST_UPSTREAM_FORWARDED_PROTO
      value: "on"
```

Omit the nginx setting for direct HTTP. Forwarded HTTPS trust is opt-in.
A TLS Ingress and a ClusterIP Service alone do not restrict access to nginx.
Enable it only when the ingress replaces client-supplied forwarding headers
and access to nginx is restricted to trusted callers. Keep the image's
default entrypoint and nginx template. If you supply a custom nginx
configuration, apply the same origin checks there. Roll out the Socket.IO workload before switching frontend traffic.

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
For an existing stack with a running backend and configurator already
complete, use this order.

1. Regenerate saved Compose YAML **before starting the new websocket
   image**. For multi-bench, include the updated
   `overrides/compose.multi-bench.yaml` and check that `websocket` joins
   only `bench-network`. Remove any local overrides that reconnect it to
   `mariadb-network`.
2. Recreate `websocket` with that configuration using
   `up -d --no-deps --force-recreate websocket`.
3. On multi-bench, verify that every address returned for `backend` belongs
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

4. Recreate `frontend` using `up -d --no-deps --force-recreate frontend`.
   Recreate `nginx-proxy` or any separate custom-domain proxies with
   their updated overrides. Repeat the websocket step when changing the
   shared connection settings.

Sign in through each public hostname. In the network panel check that the
Socket.IO connection joins the site namespace and receives a user notification.
A polling response alone only establishes the transport. If you see a 403,
check the hostname, port and forwarded scheme at each proxy hop.
