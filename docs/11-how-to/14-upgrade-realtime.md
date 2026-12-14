---
title: Upgrade Socket.IO deployments
---

# Upgrade Socket.IO deployments

Update the websocket image first. If you use custom domains or a shared
database, also update the corresponding Compose overrides before enabling
the new frontend.

## Check the runtime

Use an image with this repository's updated nginx template. Rebuild custom
images, including the base used for layered builds. Check the Frappe framework
version inside the image with `bench version`. The internal callback requires
**Frappe v15.124.0 or later on v15**, or **v16.53.0 or later on v16**.
The updated image stops the Socket.IO process if Frappe ignores the
internal callback settings. An ERPNext tag alone does not establish the
framework version.

## Configure the internal backend

Keep the image entrypoint. It recognizes the existing
`node /home/frappe/frappe-bench/apps/frappe/socketio.js` command, so
standard Compose and quick-start deployments can upgrade the image with
their existing command. At startup, the websocket process reads the bench
settings and uses a private configuration for callbacks. It leaves the
shared settings unchanged. A global `webserver_port` can add the internal
port to public links on v15. Review any existing global setting.

In Compose, the websocket container defaults to `BACKEND=backend:8000`. Set `BACKEND`
on **both** frontend and websocket when using another internal HTTP
endpoint. Use a trusted DNS name or IP and port. Keep Gunicorn and
Socket.IO private. In multi-bench deployments use the updated
`compose.multi-bench.yaml` so realtime resolves the backend on its own
bench network.

### Helm

The stable v16 publication job checks the ERPNext chart before tagging
images. Maintainers can run the same check with Helm, yq v4 and jq installed
by passing a local checkout of the chart to
`.github/scripts/check_helm_realtime.sh /path/to/helm/erpnext`.

Check the rendered Deployment manifests before changing the image tag.
Set the socketio container's `BACKEND` to the same address as nginx. When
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

Omit the nginx setting for direct HTTP. Enable it only when the ingress
replaces client-supplied forwarding headers and access to nginx is restricted
to trusted callers. Use the image's default entrypoint and nginx template.
If you supply a custom nginx configuration, apply the same origin checks
there. Roll out the Socket.IO workload before switching frontend traffic.

## Check the proxy

Allow only the intended public hostnames at the edge. Preserve `Host`, including
any non-default public port, and pass the browser's `Origin` through unchanged.
With TLS termination, [configure trusted HTTPS forwarding](13-configure-forwarded-https.md).
The frontend checks the scheme, hostname and effective port on `/socket.io`.
DNS names are case-insensitive. Explicit default ports (HTTP 80 and HTTPS 443) and omitted default ports are equivalent.
It supplies the public origin when a same-origin polling request omits it.

For a single site behind a different public name, set
`FRAPPE_SITE_NAME_HEADER` to the site directory name. For a shared frontend,
[map aliases to sites](../02-setup/07-single-server-example.md#create-custom-domain-to-existing-site).
Migrate existing `BASE_SITE` routes there, including any separately deployed
Caddy projects. Remove proxy rules that rewrite the public host.

## Deploy and verify

Regenerate saved Compose YAML with the original project name, env file and
overrides. Deploy the updated websocket service before enabling the new
frontend. With the usual Compose options, run `up -d --force-recreate websocket`
and then `up -d --force-recreate frontend`. Recreate any custom-domain proxies
with their updated overrides. Repeat the websocket step when changing the
shared connection settings.

Sign in through each public hostname. In the network panel check that the
Socket.IO connection joins the site namespace and receives a user notification.
A polling response alone only establishes the transport. If you see a 403,
check the hostname, port and forwarded scheme at each proxy hop.
