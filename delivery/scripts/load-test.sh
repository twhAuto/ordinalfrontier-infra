#!/usr/bin/env bash
# Runs the application's smoke load scenario against production with the CI service credential
# and writes a k6 summary. K6_VUS and K6_DURATION set the load.

set -Eeuo pipefail
# Keep credentials out of a trace.
set +x

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=../lib/application-files.sh
source "${project_dir}/delivery/lib/application-files.sh"
# shellcheck source=../lib/deployment-environment.sh
source "${project_dir}/delivery/lib/deployment-environment.sh"
# shellcheck source=../../scripts/ci/tool-versions.env
source "${project_dir}/scripts/ci/tool-versions.env"

if [[ "${DEPLOY_ENV:-}" != production ]]; then
  echo 'This load test is for production; set DEPLOY_ENV=production.' >&2
  exit 2
fi
: "${BATTLEFIELD_ACCESS_SERVICE_TOKEN_FILE:?The load test requires a CI service credential file}"
scenario="${application_dir}/${application_load_scenario}"
if [[ ! -f "${scenario}" ]]; then
  echo "Load scenario not found: ${scenario}. BATTLEFIELD_APPLICATION_DIR must name a checkout of the application." >&2
  exit 1
fi
# Containers do not inherit the agent's trusted private certificate authorities.
ca_bundle="${K6_CA_BUNDLE:-/etc/ssl/certs/ca-certificates.crt}"
if [[ ! -f "${ca_bundle}" || ! -r "${ca_bundle}" || ! -s "${ca_bundle}" ]]; then
  echo "k6 CA bundle must be a readable, nonempty file: ${ca_bundle}" >&2
  exit 1
fi

battlefield_env_preflight

# The deployed settings decide which credential is right, as in the smoke test.
deployed_setting() {
  kubectl --context "${KUBERNETES_CONTEXT}" --namespace "${KUBERNETES_NAMESPACE}" --request-timeout=10s \
    get secret "${SMOKE_TEST_AUTH_SECRET_NAME:-battlefield-auth}" -o "jsonpath={.data.$1}" | base64 --decode
}
auth_mode="$(deployed_setting BATTLEFIELD_AUTH_MODE)"
if [[ "${auth_mode}" != cloudflare ]]; then
  echo 'The production load test requires Cloudflare authentication.' >&2
  exit 1
fi
ci_client_id="$(deployed_setting BATTLEFIELD_ACCESS_CI_CLIENT_ID)"
python3 "${project_dir}/delivery/lib/access_service.py" --origin "${TARGET_URL}" --client-id "${ci_client_id}"

report_dir="${project_dir}/artifacts/performance"
mkdir -p "${report_dir}"
# The credential is a read-only file in the container, never an argument or a variable. Of the
# application's checkout, the container sees only the folder of the scenario.
docker run --rm --network host --user "$(id -u):$(id -g)" \
  -v "$(realpath -- "${ca_bundle}"):/certs/ca-bundle.crt:ro" -e SSL_CERT_FILE=/certs/ca-bundle.crt \
  -v "$(realpath -- "${BATTLEFIELD_ACCESS_SERVICE_TOKEN_FILE}"):/run/battlefield-access.json:ro" \
  -e BATTLEFIELD_K6_SERVICE_FILE=/run/battlefield-access.json \
  -e TARGET_URL="${TARGET_URL}" -e K6_VUS="${K6_VUS:-3}" -e K6_DURATION="${K6_DURATION:-30s}" \
  -v "$(dirname -- "${scenario}"):/scenario:ro" -v "${report_dir}:/reports" \
  "${K6_IMAGE}" run --summary-export=/reports/k6-summary.json "/scenario/$(basename -- "${scenario}")"
