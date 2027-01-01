#!/usr/bin/env bash

# What infra takes from the application, starting with its files. BATTLEFIELD_APPLICATION_DIR names
# the checkout of the application; by default it is this one. Scripts in other languages read
# the same variable.
application_dir="${BATTLEFIELD_APPLICATION_DIR:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)}"
if [[ "${application_dir}" != /* || ! -d "${application_dir}" ]]; then
  echo 'BATTLEFIELD_APPLICATION_DIR must be the absolute path of a checkout of the application.' >&2
  return 1
fi

application_manifests=(
  infra/deploy/base/application
  infra/deploy/base/application-monitoring
  infra/deploy/base/application-route
  infra/deploy/base/application-settings
  infra/deploy/base/migration
  infra/deploy/overlays/local/application
  infra/deploy/overlays/local/migration
)

# What the checks of a running release use: a k6 scenario of the application, and the reads that
# the security scan records, each with the list that its JSON answer must hold.
application_load_scenario=backend/test/performance/k6-smoke.js
application_scan_reads=(/v1/scenarios=scenarios)

# Where the application states the version of what its AI gateway and the CLI worker say to each other.
application_task_protocol=backend/internal/platform/agents/contract.go

# Copy the manifests of infra and of the application into one tree, each at its own path, so that
# they find each other. A checkout may hold private environment files, which are left out.
stage_manifests() {
  local root="$1" folder
  mkdir -p "${root}/services"
  cp -R "${project_dir}"/services/{gateway,infrastructure,logging-collector,observability} "${root}/services/"
  cp -R "${project_dir}/environments" "${root}/"
  for folder in "${application_manifests[@]}"; do
    mkdir -p "${root}/${folder%/*}"
    cp -R "${application_dir}/${folder}" "${root}/${folder}"
  done
  # What the application changes for a local cluster joins the local environment here.
  for folder in application migration; do
    mv "${root}/infra/deploy/overlays/local/${folder}" "${root}/environments/local/${folder}"
    sed -i 's#\.\./\.\./\.\./base/#../../../infra/deploy/base/#' "${root}/environments/local/${folder}/kustomization.yaml"
  done
  find "${root}/services" "${root}/environments" "${root}/infra" -name '*.env' -delete
}
