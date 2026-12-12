---
title: Upgrade Socket.IO deployments
---

# Upgrade Socket.IO deployments

Update both the frontend image and the Compose files. If you use custom
domains, migrate their routing before exposing the new frontend.

## Check the runtime

Use an image with this repository's updated nginx template. Rebuild custom
images, including the base used for layered builds. Check the Frappe framework
version inside the image with `bench version`. The internal callback requires
**Frappe v15.124.0 or later on v15**, or **v16.53.0 or later on v16**.
Older versions can use the request origin for server callbacks. An ERPNext
tag alone does not establish the framework version.

The Compose `websocket` command reads the shared bench settings at startup and
gives Node a private configuration for callbacks to `http://backend:8000`.
It leaves the shared settings unchanged. A global `webserver_port` can add
the internal port to public links on v15. Review any existing global setting
before upgrading.

For a custom deployment, use the same websocket command or configure
`webserver_host` and `webserver_port` for the realtime process only. Point
both nginx and realtime at the same trusted backend. Keep the backend and
Socket.IO ports private. In multi-bench deployments the websocket service
uses the bench network to reach Redis and the local backend.

## Check the proxy

Allow only the intended public hostnames at the edge. Preserve `Host`, including
any non-default public port, and pass the browser's `Origin` through unchanged.
With TLS termination, [configure trusted HTTPS forwarding](13-configure-forwarded-https.md).
The frontend rejects a different scheme, hostname or port on `/socket.io`.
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
