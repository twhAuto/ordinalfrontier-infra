#!/usr/bin/env bash
# Verifies configured registry image digests and Cosign evidence before deployment uses
# them.

set -Eeuo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=../../scripts/ci/tool-versions.env
source "${project_dir}/scripts/ci/tool-versions.env"
public_key="${COSIGN_PUBLIC_KEY_FILE:?COSIGN_PUBLIC_KEY_FILE is required}"
docker_config_dir="${DOCKER_CONFIG:-${HOME}/.docker}"
container_user="$(id -u):$(id -g)"
report_dir="${VERIFY_ARTIFACT_DIR:-${project_dir}/artifacts/deployment-verification}"
mkdir -p "${report_dir}"

# The file holds two keys while the signing key is replaced. Cosign reads only the first key of a file.
key_dir="$(mktemp -d "${TMPDIR:-/tmp}/battlefield-keys.XXXXXX")"
trap 'rm -rf -- "${key_dir}"' EXIT
awk -v directory="${key_dir}" '
  /^-----BEGIN PUBLIC KEY-----/ { file = directory "/" (++number) ".pub" }
  file { print >file }
  /^-----END PUBLIC KEY-----/ { file = "" }
' "${public_key}"
if [[ ! -s "${key_dir}/1.pub" ]]; then
  echo "COSIGN_PUBLIC_KEY_FILE holds no public key." >&2
  exit 1
fi

cosign_run() {
  docker run --rm \
    --user "${container_user}" \
    --env HOME=/tmp \
    --env DOCKER_CONFIG=/docker-config \
    --volume "${docker_config_dir}:/docker-config:ro" \
    --volume "${key_dir}:/verification-key:ro" \
    "${COSIGN_IMAGE}" "$@"
}

# All evidence of an image must come from the one key that is given here. The caller tests the result, so
# Bash does not stop at a failed command by itself.
verify_evidence() {
  local component="$1" reference="$2" expected_revision="$3" key="$4"
  local signature_report="${report_dir}/${component}-signature.json"
  local annotation_args=() type safe_type
  if [[ -n "${expected_revision}" ]]; then
    annotation_args=(--annotations "revision=${expected_revision}")
  fi
  # Cosign 3.0.2 bundle signatures omit revision annotations. Verify the
  # separately published legacy signature to enforce the signed commit binding.
  cosign_run verify --new-bundle-format=false --key "/verification-key/${key}" \
    "${annotation_args[@]}" "${reference}" >"${signature_report}" || return 1
  if [[ -z "${expected_revision}" ]] && ! grep -Eq '"revision"[[:space:]]*:[[:space:]]*"[0-9a-f]{40}"' "${signature_report}"; then
    echo "${component} signature has no full commit revision annotation." >&2
    return 1
  fi
  for type in cyclonedx slsaprovenance https://autonomous-battlefield.dev/attestations/ai-manifest/v1; do
    safe_type="$(printf '%s' "${type}" | tr '/:' '--')"
    cosign_run verify-attestation --key "/verification-key/${key}" \
      --type "${type}" "${reference}" >"${report_dir}/${component}-${safe_type}.json" || return 1
  done
}

verify_ref() {
  local component="$1"
  local reference="$2"
  local expected_revision="$3"
  local key
  [[ "${reference}" =~ ^[a-z0-9][a-z0-9._:/-]+@sha256:[0-9a-f]{64}$ ]] || {
    echo "Invalid ${component} digest reference." >&2
    return 1
  }
  if [[ -n "${expected_revision}" && ! "${expected_revision}" =~ ^[0-9a-f]{40}$ ]]; then
    echo "Invalid expected ${component} revision." >&2
    return 1
  fi
  # Messages of a key that does not fit are shown only if no key fits.
  : >"${key_dir}/failures"
  for key in "${key_dir}"/*.pub; do
    if verify_evidence "${component}" "${reference}" "${expected_revision}" "$(basename -- "${key}")" 2>"${key_dir}/messages"; then
      cat -- "${key_dir}/messages" >&2
      return 0
    fi
    cat -- "${key_dir}/messages" >>"${key_dir}/failures"
  done
  cat -- "${key_dir}/failures" >&2
  return 1
}

verify_ref backend "${1:?backend digest reference required}" "${BACKEND_IMAGE_REVISION:-}"
if [[ -n "${2:-}" ]]; then
  verify_ref frontend "$2" "${FRONTEND_IMAGE_REVISION:-}"
fi
