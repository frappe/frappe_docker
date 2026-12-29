---
title: Setup Overview
---

The purpose of this document is to give you an overview of how the Frappe Docker containers are structured.

# 🐳 Images

There are **four predefined Dockerfiles** available in the `/images` directory.

| Dockerfile     | Ingredients                                                                                                                                                                  | Purpose & Use Case                                                                                                                                              |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **bench**      | Sets up only the Bench CLI.                                                                                                                                                  | Used for **development** or debugging. Provides the command-line tooling but does not include runtime services.                                                 |
| **custom**     | Multi-purpose Python backend built from a plain Python image. Includes everything needed to run a Frappe instance via a Compose setup. Installs apps defined in `apps.json`. | Suitable for **production** and **testing**. Ideal when you need control over dependencies (e.g. trying new Python or Node versions).                           |
| **layered**    | Final contents are the same as `custom`, but it is based on **prebuilt images from [Docker Hub](https://hub.docker.com/u/frappe)**.                                          | Great for **production builds** when you’re fine with the dependency versions managed by Frappe. Builds much faster since the base layers are already prepared. |
| **production** | Similar to `custom` (built from a Python base image), but installs **only Frappe and ERPNext**. Not customizable with `apps.json`.                                           | Best for **quick starts** or exploration. For real deployments or CI/CD pipelines, `custom` or `layered` are preferred because they offer more flexibility.     |

---

These images include everything needed to run all processes required by the Frappe framework
(see [Bench Procfile reference](https://frappeframework.com/docs/v14/user/en/bench/resources/bench-procfile)).

- The `bench` image only sets up the CLI tool.
- The other images (`custom`, `layered`, and `production`) go further — enabling a nearly **plug-and-play** setup for ERPNext and custom apps.

> We use [multi-stage builds](https://docs.docker.com/develop/develop-images/multistage-build/) and [Docker Buildx](https://docs.docker.com/engine/reference/commandline/buildx/) to maximize layer reuse and make our builds more efficient.

# 🏗️ Compose

Once images are built, containers are orchestrated using a [compose file](https://docs.docker.com/compose/compose-file/). The main compose.yaml provides core services, networking, and volumes for any Frappe setup.

Use Docker Compose v2.17.0 or later for `compose.yaml`. Compose [restarts the frontend](https://docs.docker.com/compose/how-tos/startup-order/)
when it updates the backend or Socket.IO so nginx resolves their new addresses.
For changes to an existing deployment, see [Apply configuration changes](04-env-variables.md#apply-configuration-changes).

The v16 Compose files require Frappe Framework v16.60.0 or later for Flow.
When upgrading, pull the updated images even if the ERPNext tag is the same.
For custom or layered builds, rebuild with the current recipes and base images.

## 🛠️ Services

| Service          | Role            | Purpose                                                                                                                                                                                                          |
| ---------------- | --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **configurator** | Setup           | Updates `common_site_config.json` so Frappe knows how to access db and redis. It is executed on every `docker-compose up` (and exited immediately). Other services start after this container exits successfully |
| **backend**      | Runtime         | [Werkzeug server](https://werkzeug.palletsprojects.com/en/2.0.x/)                                                                                                                                                |
| **frontend**     | Proxy           | [nginx](https://www.nginx.com) server that serves JS/CSS assets and routes incoming requests                                                                                                                     |
| **websocket**    | Real-time       | Node server that runs [Socket.IO](https://socket.io)                                                                                                                                                             |
| **queue-\_**     | Background Jobs | Python servers that run job queues using [rq](https://python-rq.org)                                                                                                                                             |
| **scheduler**    | Task Automation | Python server that runs tasks on schedule using [schedule](https://schedule.readthedocs.io/en/stable/)                                                                                                           |
| **flow-server**  | Flow agents     | Runs agents for all sites on the bench and sends results to the [internal backend](04-env-variables.md#frontend-nginx-configuration-inside-the-frontend-container).                                              |

To check that the backend can reach Flow, run the following with your usual Compose files.

```sh
docker compose exec backend curl -fsS --unix-socket flow-server/flow.sock http://localhost/healthz
```

Expect `{"ok":true}`. For live chat updates behind a proxy that terminates TLS,
follow the [forwarded HTTPS guide](../11-how-to/13-configure-forwarded-https.md).

## 🧩 Overrides

Additional functionality can be added using [overrides](https://docs.docker.com/compose/extends/). These files modify existing services or add new ones without changing the main `compose.yaml`.

Example: The main compose file has no database service, but `compose.mariadb.yaml` adds MariaDB. See [overrides.md](05-overrides.md) for the complete list of available overrides and how to use them.

---

**Next:** [Build Setup →](02-build-setup.md)

**See also:** [Setup Examples](06-setup-examples.md) for practical deployment scenarios.
