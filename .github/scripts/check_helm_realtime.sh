#!/bin/bash
# A stable v16 image also updates the Helm chart. Check its rendered settings
# before moving the image tags consumed by the chart release.
set -euo pipefail

helm template review "${1:?pass the erpnext chart directory}" \
  --set persistence.worker.storageClass=local \
  --set fullnameOverride=accounts \
  --set worker.gunicorn.service.port=8765 \
  --set ingress.enabled=true \
  --set 'ingress.tls[0].secretName=example' \
  --show-only templates/deployment-socketio.yaml \
  --show-only templates/deployment-nginx.yaml |
  yq -o=json '.spec.template.spec.containers[]' |
  jq -se '
    def setting($service; $key):
      [.[] | select(.name == $service) | .env[]? | select(.name == $key) | .value];
    setting("socketio"; "BACKEND") == ["accounts-gunicorn:8765"] and
    setting("nginx"; "TRUST_UPSTREAM_FORWARDED_PROTO") == ["on"]
  ' || {
    echo "The ERPNext chart must configure the Socket.IO backend and trusted TLS ingress before release." >&2
    exit 1
  }
