#!/usr/bin/env bash
# Real Vault/Ansible tests only touch synthetic inputs under a private temp directory.
set -Eeuo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
BATTLEFIELD_TEST_ANSIBLE_BIN="$("${project_dir}/foundation/scripts/server.sh" tools)"
export BATTLEFIELD_TEST_ANSIBLE_BIN
ANSIBLE_CONFIG="${project_dir}/foundation/ansible/ansible.cfg" "${BATTLEFIELD_TEST_ANSIBLE_BIN}/ansible-playbook" \
  -i "${project_dir}/foundation/ansible/syntax-inventory.ini" \
  "${project_dir}/foundation/ansible/site.yml" --syntax-check
python3 "${project_dir}/scripts/test/test-server-bootstrap.py"
python3 "${project_dir}/scripts/test/test-server-rehearsal.py"
python3 "${project_dir}/scripts/test/test-data-storage.py"
python3 "${project_dir}/scripts/test/test-platform.py"
python3 "${project_dir}/scripts/test/test-vm.py"
python3 "${project_dir}/scripts/test/check-vm-terraform.py"

ANSIBLE_CONFIG="${project_dir}/foundation/ansible/ansible.cfg" "${BATTLEFIELD_TEST_ANSIBLE_BIN}/ansible-playbook" \
  -i "${project_dir}/foundation/ansible/syntax-inventory.ini" \
  "${project_dir}/foundation/ansible/k3s.yml" --syntax-check
python3 "${project_dir}/scripts/test/test-k3s.py"

ANSIBLE_CONFIG="${project_dir}/foundation/ansible/ansible.cfg" "${BATTLEFIELD_TEST_ANSIBLE_BIN}/ansible-playbook" \
  -i "${project_dir}/foundation/ansible/syntax-inventory.ini" \
  "${project_dir}/foundation/ansible/cli.yml" --syntax-check
python3 "${project_dir}/scripts/test/test-cli-bootstrap.py"
# Pinned Ansible Python, so the job/bootstrap worker environment equivalence check runs.
"${BATTLEFIELD_TEST_ANSIBLE_BIN}/python" "${project_dir}/scripts/test/test-cli-worker.py"
ANSIBLE_CONFIG="${project_dir}/foundation/ansible/ansible.cfg" "${BATTLEFIELD_TEST_ANSIBLE_BIN}/ansible-playbook" \
  -i "${project_dir}/foundation/ansible/syntax-inventory.ini" \
  "${project_dir}/foundation/ansible/cli-vm.yml" --syntax-check
python3 "${project_dir}/scripts/test/test-cli-vm.py"

ANSIBLE_CONFIG="${project_dir}/foundation/ansible/ansible.cfg" "${BATTLEFIELD_TEST_ANSIBLE_BIN}/ansible-playbook" \
  -i "${project_dir}/foundation/ansible/syntax-inventory.ini" \
  "${project_dir}/foundation/ansible/ci.yml" --syntax-check
python3 "${project_dir}/scripts/test/test-ci-bootstrap.py"

ANSIBLE_CONFIG="${project_dir}/foundation/ansible/ansible.cfg" "${BATTLEFIELD_TEST_ANSIBLE_BIN}/ansible-playbook" \
  -i localhost, "${project_dir}/foundation/ansible/cloudflare.yml" --syntax-check
python3 "${project_dir}/scripts/test/test-cloudflare.py"

ANSIBLE_CONFIG="${project_dir}/foundation/ansible/ansible.cfg" "${BATTLEFIELD_TEST_ANSIBLE_BIN}/ansible-playbook" \
  -i "${project_dir}/foundation/ansible/syntax-inventory.ini" "${project_dir}/foundation/ansible/https.yml" --syntax-check
python3 "${project_dir}/scripts/test/test-local-https.py"
