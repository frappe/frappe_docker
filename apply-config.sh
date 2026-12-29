#!/bin/sh
# Use the deployment's normal Compose options (-p, --env-file, -f, ...).
set -eu

# Check the proposed target before Compose replaces any running services.
docker compose "$@" run --rm --no-deps -T --entrypoint node configurator /usr/local/lib/check-backend.js

# Refresh every reader, even if a one-off migrator already ran the configurator.
exec docker compose "$@" up -d --force-recreate \
  configurator backend websocket queue-short queue-long scheduler flow-server frontend
