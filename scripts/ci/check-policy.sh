#!/usr/bin/env bash
# Scans the Git history for secrets and the infrastructure code for risky settings, and
# validates the rendered Kubernetes manifests against their schemas and the workload policy.
set -Eeuo pipefail

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=scripts/ci/tool-versions.env
source "${project_dir}/scripts/ci/tool-versions.env"
artifact_dir="${SECURITY_ARTIFACT_DIR:-${project_dir}/artifacts/security}"
mkdir -p "${artifact_dir}"
manifests="${artifact_dir}/rendered-manifests.yaml"
failure=0

# check NAME REPORT COMMAND...: run one check, keep its report and continue with the next.
check() {
  local name="$1" report="${artifact_dir}/$2"
  shift 2
  echo "${name}..."
  if ! "$@" >"${report}"; then
    echo "${name} failed; see ${report}." >&2
    failure=1
  fi
}

"${project_dir}/scripts/ci/render-security-manifests.sh" >"${manifests}"

# A pull request scans its own commits; any other run scans the whole history.
gitleaks_range=()
if [[ -n "${CHANGE_TARGET:-}" ]]; then
  merge_base="$(git -C "${project_dir}" merge-base "origin/${CHANGE_TARGET}" HEAD)"
  gitleaks_range=(--log-opts "${merge_base}..HEAD")
fi
check 'Secret scan' gitleaks.json docker run --rm --network none \
  --volume "${project_dir}:/repo:ro" --workdir /repo "${GITLEAKS_IMAGE}" \
  git --redact=100 --config /repo/.gitleaks.toml --report-format json --report-path - "${gitleaks_range[@]}"
check 'Infrastructure code scan' trivy-filesystem.json docker run --rm \
  --volume "${project_dir}:/project:ro" --workdir /project "${TRIVY_IMAGE}" \
  fs --quiet --scanners secret,misconfig --severity HIGH,CRITICAL --exit-code 1 --skip-dirs artifacts --format json .
check 'Kubernetes configuration scan' trivy-kubernetes.json docker run --rm \
  --volume "${artifact_dir}:/reports:ro" "${TRIVY_IMAGE}" \
  config --quiet --severity HIGH,CRITICAL --exit-code 1 --format json /reports/rendered-manifests.yaml
check 'Kubernetes schemas' kubeconform.txt docker run --rm --interactive "${KUBECONFORM_IMAGE}" \
  -strict -summary -ignore-missing-schemas <"${manifests}"
check 'Workload policy' conftest.json docker run --rm --network none \
  --volume "${project_dir}/infra/deploy/policy/kubernetes:/policy:ro" --volume "${artifact_dir}:/reports:ro" \
  "${CONFTEST_IMAGE}" test /reports/rendered-manifests.yaml --policy /policy --all-namespaces --output json

exit "${failure}"
