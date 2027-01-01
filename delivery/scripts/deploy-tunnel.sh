#!/usr/bin/env bash
# Public tunnel deployment. Running it activates the tunnel; a delivery passes --if-running, which only
# updates a tunnel that is already running.
set -Eeuo pipefail
set +x
umask 077
[[ "$#" == 0 || "$*" == --if-running ]] || { echo "Usage: $0 [--if-running]" >&2; exit 1; }
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
source "${project_dir}/delivery/lib/deployment-environment.sh"
[[ "${DEPLOY_ENV:-production}" == production ]] || { echo 'Tunnel deployment requires production.' >&2; exit 1; }
export DEPLOY_ENV=production
battlefield_env_preflight
if [[ "${DEPLOY_ENV}" == production && -z "${BATTLEFIELD_OPERATION_LOCK_FD:-}" ]]; then
  exec python3 "${project_dir}/foundation/scripts/operation-lock.py" -- "$0" "$@"
fi
if [[ "${DEPLOY_ENV}" == production ]]; then
  python3 "${project_dir}/foundation/scripts/operation-lock.py" --check
fi
tunnel_kubectl() { kubectl --context "${KUBERNETES_CONTEXT}" -n "${KUBERNETES_NAMESPACE}" "$@"; }
if [[ "${1:-}" == --if-running ]]; then
  running_replicas="$(tunnel_kubectl get deployment battlefield-tunnel --ignore-not-found -o 'jsonpath={.spec.replicas}')"
  if [[ "${running_replicas:-0}" == 0 ]]; then
    echo 'The public tunnel is not running, so it stays as it is.'
    exit 0
  fi
fi
runtime_dir="$(mktemp -d)"
trap 'rm -rf -- "${runtime_dir}"' EXIT
python3 "${project_dir}/delivery/scripts/prepare-limited-production.py" --output "${runtime_dir}"
# The rollout that follows an update applies the network policies itself.
[[ -n "${running_replicas:-}" ]] || tunnel_kubectl apply -f "${runtime_dir}/network-policies.json"
tunnel_kubectl create secret generic battlefield-tunnel \
  --from-file="credentials.json=${BF_TUNNEL_CREDENTIALS_FILE}" --dry-run=client -o yaml | tunnel_kubectl apply -f -
if [[ -z "${running_replicas:-}" ]]; then
  tunnel_kubectl apply -f "${runtime_dir}/tunnel.json"
else
  # Applying the whole Deployment would set its replicas, and so reopen a tunnel that an operator stopped
  # since the check above. The patch changes only the pods, and fails if the replicas are not as they were.
  python3 - "${runtime_dir}" "${running_replicas}" <<'PYTHON'
import json
import pathlib
import sys

directory = pathlib.Path(sys.argv[1])
config, deployment = json.loads((directory / 'tunnel.json').read_text())['items']
(directory / 'tunnel-config.json').write_text(json.dumps(config))
(directory / 'tunnel-patch.json').write_text(json.dumps([
    {'op': 'test', 'path': '/spec/replicas', 'value': int(sys.argv[2])},
    {'op': 'replace', 'path': '/spec/template', 'value': deployment['spec']['template']}]))
PYTHON
  tunnel_kubectl apply -f "${runtime_dir}/tunnel-config.json"
  tunnel_kubectl patch deployment battlefield-tunnel --type=json --patch-file "${runtime_dir}/tunnel-patch.json" || {
    echo 'The connectors were not updated. If the tunnel was stopped or scaled meanwhile, start the delivery again.' >&2
    exit 1
  }
fi
tunnel_kubectl rollout status deployment/battlefield-tunnel --timeout=180s
