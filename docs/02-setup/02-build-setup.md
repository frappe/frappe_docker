---
title: Build Setup
---

This guide walks you through building Frappe images from the repository resources.

# Prerequisites

- git
- Docker with Buildx, or Podman (see [builder compatibility](#builder-compatibility))
- docker compose v2 or podman compose

> Install containerization software according to the official maintainer documentation. Avoid package managers when not recommended, as they frequently cause compatibility issues.

## Builder compatibility

Use Docker with BuildKit/Buildx or Podman with Buildah. The `custom` and `layered` images require support for [build secret mounts](https://docs.docker.com/build/building/secrets/) (`RUN --mount=type=secret`) to read `apps.json`.

The Containerfiles select the stable Dockerfile frontend with `# syntax=docker/dockerfile:1`. Bench permissions are applied with `chmod` in the builder stage, so symbolic `COPY --chmod` support is not required.

# Clone this repo

```bash
git clone https://github.com/frappe/frappe_docker
cd frappe_docker
```

# Define custom apps

If you don't want to include custom apps in the image, skip this section.

To include custom apps in your image, create an `apps.json` file in the repository root:

```json
[
  {
    "url": "https://github.com/frappe/erpnext",
    "branch": "version-16"
  },
  {
    "url": "https://github.com/frappe/hrms",
    "branch": "version-16"
  },
  {
    "url": "https://github.com/frappe/helpdesk",
    "branch": "main"
  }
]
```

# Build custom images

## Manually

Choose the appropriate build command based on your container runtime and desired image type. This example builds the `layered` image with the custom `apps.json` you created.

> **Security note:** The `apps.json` file is passed as a [BuildKit secret](https://docs.docker.com/build/building/secrets/) so that private repository tokens are **never** stored in image layer metadata. Do not use `--build-arg` for `apps.json` — build arguments are permanently visible via `docker image history`.

`Docker`:

```bash
docker build \
 --no-cache \
 --build-arg=FRAPPE_PATH=https://github.com/frappe/frappe \
 --build-arg=FRAPPE_BRANCH=version-16 \
 --secret=id=apps_json,src=apps.json \
 --tag=custom:16 \
 --file=images/layered/Containerfile .
```

`Podman`:

```bash
podman build \
 --no-cache \
 --build-arg=FRAPPE_PATH=https://github.com/frappe/frappe \
 --build-arg=FRAPPE_BRANCH=version-16 \
 --secret=id=apps_json,src=apps.json \
 --tag=custom:16 \
 --file=images/layered/Containerfile .
```

## Automated

This repository is fully suited for automated builds, i.e. using CI/CD pipelines.

To choose and configure when a CI build fetches fresh application sources, follow [Control application-source refreshes in CI builds](../11-how-to/06-control-source-refreshes-in-ci-builds.md). For the deployment migration stage, see [Automate site migrations](../11-how-to/11-automate-site-migrations.md).

## Build args, secrets and flags

| Variable             | Purpose                                                                                                                       |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------- |
| **Frappe Framework** |                                                                                                                               |
| FRAPPE_PATH          | Repository URL for Frappe framework source code. Defaults to <https://github.com/frappe/frappe>                               |
| FRAPPE_BRANCH        | Branch to use for Frappe framework. Defaults to version-16                                                                    |
| **Custom Apps**      |                                                                                                                               |
| CACHE_BUST           | Can be used to invalidate the cached layer. See [Build cache reference](../12-reference/04-build-cache.md#cache-invalidation) |
| (secret) apps_json   | Passed via `--secret=id=apps_json,src=apps.json`. Never use `--build-arg` for this file.                                      |
| **Dependencies**     |                                                                                                                               |
| PYTHON_VERSION       | Python version for the base image                                                                                             |
| NODE_VERSION         | Node.js version                                                                                                               |
| DEBIAN_BASE          | Debian base version for base, custom, and bench images, defaults to `trixie` (`bookworm` for v15)                             |
| INSTALL_WKHTMLTOPDF  | Include wkhtmltopdf, defaults to `true`. See the [deprecation plan](../13-explanation/09-wkhtmltopdf-deprecation.md).         |
| WKHTMLTOPDF_VERSION  | wkhtmltopdf version                                                                                                           |
| WKHTMLTOPDF_DISTRO   | use the specified distro for debian package. Default is `bookworm`                                                            |
| INSTALL_CHROMIUM     | Configure chromium installation, defaults to `true` - needed for Frappe Workbench version >15                                 |
| PIP_INDEX_URL        | Python package index used while installing Bench and app dependencies. Defaults to `https://pypi.org/simple`                   |
| NPM_CONFIG_REGISTRY  | npm registry used while installing Node.js dependencies; also passed to Yarn and pnpm. Defaults to `https://registry.npmjs.org/` |

To use an internal package mirror, add the following build arguments to either
manual build command:

```bash
--build-arg=PIP_INDEX_URL=https://nexus.example.com/repository/pypi/simple \
--build-arg=NPM_CONFIG_REGISTRY=https://nexus.example.com/repository/npm-group/
```

These arguments affect dependency installation during the image build and
`bench init`; they are not persisted as runtime environment variables. Do not
embed registry credentials in build arguments, because build arguments are
visible in image metadata.

The custom and production images enable pnpm through Corepack. If the selected
Node.js version does not bundle Corepack, the image installs it separately.
Apps can select their pnpm version with the `packageManager` field in
`package.json`; Corepack downloads that version when the app build first uses pnpm.

# Deploy the stack

## env file

The compose file requires several environment variables. You can either export them on your system or create a `.env` file.

```bash
cp example.env custom.env
```

Edit `custom.env` to customize variables for your setup. The template includes common variables, but you can add, modify, or remove any as needed. See [env-variables.md](04-env-variables.md) for detailed descriptions of all available variables.

For this setup, make sure **at least** the following values are added to `custom.env`:

```txt
CUSTOM_IMAGE=custom
CUSTOM_TAG=16
PULL_POLICY=missing
```

> The `CUSTOM_*` variables ensure the image reference points to the recently built image.
> `PULL_POLICY` ensures Docker does not attempt to pull the image, but instead uses the locally built one (the default pull policy is `always`).

**⚠️ This is not meant to be a complete `.env` configuration guide. These are only the minimal additions required for this example.
Please have a look at [env-variables.md](04-env-variables.md) for a full description of all available variables and adjust them according to your needs.**

## Creating the final compose file

Combine the base compose file with appropriate overrides for your use case. This example adds MariaDB, Redis, and exposes ports on `:8080`:

```bash
docker compose --env-file custom.env \
    -f compose.yaml \
    -f overrides/compose.mariadb.yaml \
    -f overrides/compose.redis.yaml \
    -f overrides/compose.noproxy.yaml \
    config > compose.custom.yaml
```

This generates `compose.custom.yaml`, which you'll use to start all containers. Customize the overrides and environment variables according to your requirements.

> **NOTE**: podman compose is just a wrapper, it uses docker-compose if it is available or podman-compose if not. podman-compose have an issue reading .env files ([Issue](https://github.com/containers/podman-compose/issues/475)) and might create an issue when running the containers.

---

**Next:** [Start Setup →](03-start-setup.md)

**Back:** [Container Overview ←](01-overview.md)

**See also:** [Setup Examples](06-setup-examples.md) for practical deployment scenarios.
