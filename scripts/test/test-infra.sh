#!/usr/bin/env bash
# Regression suites for servers, clusters and delivery; external mutations use doubles.
set -Eeuo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
for suite in deployment-components kind-deployment deployment-environment registry-verification langfuse-detection; do
  bash "${project_dir}/scripts/test/test-${suite}.sh"
done
for suite in image-pins k3s-delivery k3s-delivery-rehearsal production-checks ai-policy access-service limited-launch production-preparation production-hardening agent-vm-host kyverno-policy image-rejection retention-report release-pin observability ensure-helm; do
  python3 "${project_dir}/scripts/test/test-${suite}.py"
done
# The pinned Ansible Python brings the PyYAML that these suites need.
tools="$("${project_dir}/foundation/scripts/server.sh" tools)"
for suite in repository-rules network-policies; do
  "${tools}/python" "${project_dir}/scripts/test/test-${suite}.py"
done
node --test "${project_dir}/scripts/test/prometheus-targets.test.cjs"

bash "${project_dir}/scripts/test/test-server-bootstrap.sh"
