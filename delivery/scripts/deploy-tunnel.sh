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
if [[ "${1:-}" == --if-running ]]; then
  replicas="$(kubectl --context "${KUBERNETES_CONTEXT}" -n "${KUBERNETES_NAMESPACE}" get deployment battlefield-tunnel \
    --ignore-not-found -o 'jsonpath={.spec.replicas}')"
  if [[ "${replicas:-0}" == 0 ]]; then
    echo 'The public tunnel is not running, so it stays as it is.'
    exit 0
  fi
fi
runtime_dir="$(mktemp -d)"
trap 'rm -rf -- "${runtime_dir}"' EXIT
python3 "${project_dir}/delivery/scripts/prepare-limited-production.py" --output "${runtime_dir}"
kubectl --context "${KUBERNETES_CONTEXT}" -n "${KUBERNETES_NAMESPACE}" apply -f "${runtime_dir}/network-policies.json"
kubectl --context "${KUBERNETES_CONTEXT}" -n "${KUBERNETES_NAMESPACE}" create secret generic battlefield-tunnel \
  --from-file="credentials.json=${BF_TUNNEL_CREDENTIALS_FILE}" --dry-run=client -o yaml | \
  kubectl --context "${KUBERNETES_CONTEXT}" -n "${KUBERNETES_NAMESPACE}" apply -f -
kubectl --context "${KUBERNETES_CONTEXT}" -n "${KUBERNETES_NAMESPACE}" apply -f "${runtime_dir}/tunnel.json"
kubectl --context "${KUBERNETES_CONTEXT}" -n "${KUBERNETES_NAMESPACE}" rollout status deployment/battlefield-tunnel --timeout=180s
