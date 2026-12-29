#!/usr/bin/env bash
# Scans recorded production responses with ZAP and writes the reports. The scanner gets no
# credentials and no network: capture-scan-traffic.py makes the few reads that CI may make.

set -Eeuo pipefail
# Keep credentials out of a trace, and the recorded responses private.
set +x
umask 077

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=../lib/application-files.sh
source "${project_dir}/delivery/lib/application-files.sh"
# shellcheck source=../lib/deployment-environment.sh
source "${project_dir}/delivery/lib/deployment-environment.sh"
# shellcheck source=../../scripts/ci/tool-versions.env
source "${project_dir}/scripts/ci/tool-versions.env"

if [[ "${DEPLOY_ENV:-}" != production ]]; then
  echo 'This security scan is for production; set DEPLOY_ENV=production.' >&2
  exit 2
fi
battlefield_env_preflight

report_dir="${project_dir}/artifacts/security/zap"
mkdir -p "${report_dir}"
rm -f -- "${report_dir}/zap-report.json" "${report_dir}/zap-report.html" "${report_dir}/coverage.json"
runtime_dir="$(mktemp -d)"
trap 'rm -rf -- "${runtime_dir}"' EXIT

python3 "${project_dir}/delivery/scripts/capture-scan-traffic.py" "${runtime_dir}" "${application_scan_reads[@]}"
docker run --rm --network none --hostname battlefield-zap --add-host battlefield-zap:127.0.0.1 --user "$(id -u):$(id -g)" \
  -e HOME=/tmp -e JAVA_TOOL_OPTIONS=-Duser.home=/tmp --workdir /tmp \
  -v "${runtime_dir}:/capture:ro" -v "${report_dir}:/zap/wrk:rw" \
  "${ZAP_IMAGE}" zap.sh -cmd -autorun /capture/plan.yaml
python3 - "${report_dir}/zap-report.json" "${TARGET_URL}" <<'PY'
import json, sys
report = json.load(open(sys.argv[1]))
if not any(site.get('@name', '').rstrip('/') == sys.argv[2].rstrip('/') for site in report.get('site', [])):
    raise SystemExit('ZAP report does not contain the authenticated application origin')
PY
# Only a finished scan says what it covered.
cp -- "${runtime_dir}/coverage.json" "${report_dir}/coverage.json"
