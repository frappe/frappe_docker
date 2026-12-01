#!/bin/bash
set -e

umask 0002

# Set variables that do not exist
if [[ -z "$BACKEND" ]]; then
  echo "BACKEND defaulting to 0.0.0.0:8000"
  export BACKEND=0.0.0.0:8000
fi
if [[ -z "$SOCKETIO" ]]; then
  echo "SOCKETIO defaulting to 0.0.0.0:9000"
  export SOCKETIO=0.0.0.0:9000
fi
if [[ -z "$NGINX_LISTEN_PORT" ]]; then
  echo "NGINX_LISTEN_PORT defaulting to 8080"
  export NGINX_LISTEN_PORT=8080
fi
if [[ -z "$TRUST_UPSTREAM_FORWARDED_PROTO" ]]; then
  export TRUST_UPSTREAM_FORWARDED_PROTO=off
fi
case "$TRUST_UPSTREAM_FORWARDED_PROTO" in
on | off) ;;
*)
  echo "TRUST_UPSTREAM_FORWARDED_PROTO must be on or off" >&2
  exit 1
  ;;
esac
if [[ -z "$UPSTREAM_REAL_IP_ADDRESS" ]]; then
  echo "UPSTREAM_REAL_IP_ADDRESS defaulting to 127.0.0.1"
  export UPSTREAM_REAL_IP_ADDRESS=127.0.0.1
fi
if [[ -z "$UPSTREAM_REAL_IP_HEADER" ]]; then
  echo "UPSTREAM_REAL_IP_HEADER defaulting to X-Forwarded-For"
  export UPSTREAM_REAL_IP_HEADER=X-Forwarded-For
fi
if [[ -z "$UPSTREAM_REAL_IP_RECURSIVE" ]]; then
  echo "UPSTREAM_REAL_IP_RECURSIVE defaulting to off"
  export UPSTREAM_REAL_IP_RECURSIVE=off
fi
if [[ -z "$FRAPPE_SITE_NAME_HEADER" ]]; then
  # shellcheck disable=SC2016
  echo 'FRAPPE_SITE_NAME_HEADER defaulting to $host'
  # shellcheck disable=SC2016
  export FRAPPE_SITE_NAME_HEADER='$host'
fi

if [[ -z "$PROXY_READ_TIMEOUT" ]]; then
  echo "PROXY_READ_TIMEOUT defaulting to 120"
  export PROXY_READ_TIMEOUT=120
fi

if [[ -z "$CLIENT_MAX_BODY_SIZE" ]]; then
  echo "CLIENT_MAX_BODY_SIZE defaulting to 50m"
  export CLIENT_MAX_BODY_SIZE=50m
fi

# Bounds graceful shutdown (SIGQUIT). Without it nginx waits indefinitely for
# open websocket (socket.io) connections and gets SIGKILLed at the stop timeout.
if [[ -z "$NGINX_WORKER_SHUTDOWN_TIMEOUT" ]]; then
  echo "NGINX_WORKER_SHUTDOWN_TIMEOUT defaulting to 8s"
  export NGINX_WORKER_SHUTDOWN_TIMEOUT=8s
fi

NGINX_TIME_PATTERN='^[0-9]+(ms|[smhdwMy])?([0-9]+(ms|[smhdwMy])?)*$'
if [[ ! "$NGINX_WORKER_SHUTDOWN_TIMEOUT" =~ $NGINX_TIME_PATTERN ]]; then
  echo "NGINX_WORKER_SHUTDOWN_TIMEOUT must be a single nginx time value (e.g. 8s or 1m30s)" >&2
  exit 1
fi

# shellcheck disable=SC2016
envsubst '${BACKEND}
  ${SOCKETIO}
  ${NGINX_LISTEN_PORT}
  ${TRUST_UPSTREAM_FORWARDED_PROTO}
  ${UPSTREAM_REAL_IP_ADDRESS}
  ${UPSTREAM_REAL_IP_HEADER}
  ${UPSTREAM_REAL_IP_RECURSIVE}
  ${FRAPPE_SITE_NAME_HEADER}
  ${PROXY_READ_TIMEOUT}
	${CLIENT_MAX_BODY_SIZE}' \
  </templates/nginx/frappe.conf.template >/etc/nginx/conf.d/frappe.conf

exec nginx -g "daemon off; worker_shutdown_timeout ${NGINX_WORKER_SHUTDOWN_TIMEOUT};"
