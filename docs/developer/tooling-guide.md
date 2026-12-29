# Tooling guide

This guide maps the scripts here to their purpose and tests. The
[runbooks](../operations/) own the procedures that use them. The scripts that build, test
and run the game are in [its own guide](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/tooling-guide.md).

## Entry points

Each area has one entry point and one runbook. The
[server rebuild contract](../operations/server-rebuild-contract.md) connects them to state
ownership and recovery.

| Area | Entry point | Jenkins job | Runbook |
| --- | --- | --- | --- |
| Ubuntu host foundation | [`scripts/infra/server.sh`](../../scripts/infra/server.sh) → `infra/ansible/site.yml` | `battlefield-platform/host` (`infra/jenkins/Jenkinsfile.platform`) | [Server bootstrap](../operations/server-bootstrap.md), [platform jobs](../operations/platform-jobs.md) |
| Jenkins | `server.sh ci-*` → `scripts/infra/ci-bootstrap.py`, `infra/ansible/ci.yml` | None; runs outside Jenkins | [CI bootstrap](../operations/ci-bootstrap.md) |
| K3s VM | `scripts/infra/vm.py` → `infra/libvirt` (Terraform) | `battlefield-platform/vm` (`Jenkinsfile.vm`) | [K3s VM](../operations/k3s-vm.md) |
| K3s platform | `scripts/infra/k3s.py` → `infra/ansible/k3s.yml`, `infra/k3s/` | `battlefield-platform/k3s` (`Jenkinsfile.k3s`) | [K3s platform](../operations/k3s-platform.md) |
| Application delivery | [`scripts/cd/check-release.py`](../../scripts/cd/check-release.py), `deploy.sh`, `smoke-test.sh`, `rollback.sh` | `battlefield-platform/delivery` (`Jenkinsfile.delivery`) | [Release pin](../operations/jenkins.md#release-pin), [deployment](../operations/deployment.md), [K3s delivery](../operations/k3s-delivery.md) |
| Production monitoring | `scripts/infra/observability.py` → `scripts/cd/observability.sh` | `battlefield-platform/observability` (`Jenkinsfile.observability`) | [Observability operations](../operations/observability.md#change-production-monitoring) |
| CLI worker VM | `scripts/infra/cli-vm.py` → `infra/ansible/cli-vm.yml` | None | [CLI VM platform](../operations/cli-vm-platform.md) |
| CLI worker services | `server.sh cli-*` → `scripts/infra/cli-bootstrap.py`, `infra/ansible/cli.yml` | None | [CLI bootstrap](../operations/cli-bootstrap.md) |
| CLI worker repair and upgrade | `scripts/infra/cli-worker.py` | `battlefield-platform/cli` (`Jenkinsfile.cli`) | [CLI worker operations](../operations/cli-worker.md) |
| Cloudflare tunnel, DNS and Access | `scripts/infra/cloudflare.py` → `infra/ansible/cloudflare.yml` | None | [Cloudflare platform](../operations/cloudflare-platform.md) |
| Local HTTPS and retained CA | `scripts/infra/https.py` → `infra/ansible/https.yml` | None | [Local HTTPS](../operations/local-https-platform.md) |

Application delivery never runs host, VM, K3s, monitoring, CLI, Cloudflare or HTTPS
provisioning; it only runs read-only CLI worker and monitoring checks. Those are
reviewed, operator-started workflows that coordinate with production rollout through the
shared host operator lock (`scripts/infra/operation-lock.py`).

## The game's files

Scripts look for the game's files and Git history in the checkout that
`BATTLEFIELD_APPLICATION_DIR` names, an absolute path.
[`application-files.sh`](../../scripts/lib/application-files.sh) lists the game's Kubernetes
folders and combines them with those here before a deployment renders them. No script here
may name a model, a player role or a part of the game: read the value from the game's
settings, or put the code in the game.

## Delivery code

[`infra/deploy/base`](../../infra/deploy/base) contains the Kustomize resources that both
environments share. The [Kind](../../infra/deploy/overlays/local) and
[K3s](../../infra/deploy/overlays/k3s) overlays each build on it and hold only what
differs; see [Overlays](../operations/deployment.md#overlays). The Kind overlay serves the
[local monitoring stack](../operations/observability.md#run-the-local-stack) and the retained
recovery profile.

`scripts/cd/deploy.sh`, `smoke-test.sh` and `rollback.sh` are the driver-neutral
entry points the delivery job uses: `capture-rollback-images.sh` records the running
images before rollout and `rollback-on-failed-verification.sh` decides whether a
failed smoke test may call `rollback.sh`. `scripts/cd/lib/kubernetes-deployment.sh`
stages the selected overlays, `scripts/lib/k3s-delivery.py` performs read-only K3s
platform and retained-volume checks, and `scripts/lib/production_recovery.py` binds
verified images to the applied migration ledger. `scripts/lib/deployment-components.sh`
parses `DEPLOY_COMPONENTS`, which limits a deployment to part of the system.
`scripts/infra/observability.py` plans, applies and checks production monitoring; it
rolls out through `scripts/cd/observability.sh`, which shares the deployment library, and
checks through `smoke-test.sh monitoring`.

`scripts/cd/check-release.py` checks the [pinned release](../operations/jenkins.md#release-pin)
and writes its images as settings for `deploy.sh`, and `scripts/cd/pin-release.sh` opens the
pull request that changes the pin.

## Tests

`scripts/test/test-infra.sh` runs the offline suites, most through
`test-server-bootstrap.sh`, with stand-ins for real systems. Where privileged behavior
matters, an opt-in rehearsal runs only against a disposable, identity-bound VM or cloud
fixture. Test names below live in `scripts/test/`.

| Workflow | Key helpers | Offline tests | Disposable rehearsal |
| --- | --- | --- | --- |
| Host foundation | `scripts/infra/server.py`, `control-tools.py`, `inspect-host.py`; `infra/ansible/site.yml` | `test-server-bootstrap.sh`, `test-data-storage.py` | `scripts/infra/rehearse-server.py` with `scripts/test/rehearse-server-guest.py`; `rehearse-data-storage.py` |
| Jenkins | `scripts/infra/ci-bootstrap.py`, `ci-runtime.py`; `infra/ansible/ci.yml`; `infra/jenkins/` lock, JCasC and Job DSL | `test-ci-bootstrap.py` | `scripts/test/run-ci-bootstrap-rehearsal.py` |
| Platform jobs | `scripts/infra/platform.py`, `operation-lock.py`, `setup-platform.py`, `seed-platform.py`; `infra/ansible/callback_plugins/battlefield_report.py` | `test-platform.py` | — |
| K3s VM | `scripts/infra/vm.py`, `vm-policy.py`, `vm-tools.py`, `vm-state.py`; `infra/libvirt` | `test-vm.py`, `check-vm-terraform.py` | `scripts/infra/rehearse-vm.py` with `scripts/test/rehearse-vm-guest.py` |
| K3s platform | `scripts/infra/k3s.py`, `k3s-config.py`; `infra/ansible/k3s.yml` | `test-k3s.py` | `scripts/infra/rehearse-k3s.py` with `scripts/test/k3s-registry-fixture.py` |
| K3s delivery | `scripts/cd/deploy.sh`; `scripts/lib/k3s-delivery.py`, `production_recovery.py` | `test-k3s-delivery.py`, `test-k3s-delivery-rehearsal.py` | `scripts/infra/rehearse-k3s-delivery.py` |
| CLI worker VM | `scripts/infra/cli-vm.py`; `infra/ansible/cli-vm.yml`; `infra/deploy/agent-vm/*.xml` | `test-cli-vm.py` | `scripts/infra/rehearse-cli-vm.py` with `scripts/test/rehearse-cli-vm-guest.py` |
| CLI worker services | `scripts/infra/cli-bootstrap.py`; `infra/ansible/cli.yml`; `scripts/ops/render-agent-vm-host.py` | `test-cli-bootstrap.py`, `test-agent-vm-host.py` | `scripts/test/run-cli-bootstrap-rehearsal.py` with `rehearse-cli-bootstrap.py` |
| CLI worker repair | `scripts/infra/cli-worker.py`; `scripts/ci/run-cli-worker.sh` | `test-cli-worker.py` | — |
| Cloudflare | `scripts/infra/cloudflare.py`; `infra/ansible/cloudflare.yml` | `test-cloudflare.py` | `scripts/infra/rehearse-cloudflare.py` (idle cloud fixture) |
| Local HTTPS | `scripts/infra/https.py`, `https-runtime.py`; `infra/ansible/https.yml` | `test-local-https.py` | `scripts/infra/rehearse-https.py` with `scripts/test/rehearse-https-guest.py` |

`test-server-rehearsal.py` checks that every rehearsal entry point starts with ordinary
Python path settings. Other suites:

- `test-repository-rules.py` holds the rules for every file here: images are pinned by
  digest, a container declares each port once, and automation names no part of the game.
- `test-kind-deployment.sh` checks overlay staging, auth-only Secret inputs,
  collector configuration with Langfuse on and off, real Kustomize renders and
  rollout failures, using explicit Langfuse overrides so it never queries a cluster.
  `test-ensure-helm.py` and `test-langfuse-detection.sh` cover the Langfuse installer.
- `test-registry-verification.sh` covers the deployment's checks of image signatures,
  including Cosign 3 bundle summaries, retained legacy revisions and rejected evidence, and
  `test-kyverno-policy.py` the rendering of the admission policy.
- `test-release-pin.py` runs the release check and the pin script, with a local Git remote
  and stubs for the rest.
- `test-access-service.py` covers `scripts/lib/access_service.py`, which validates private CI
  credentials, and `scripts/ops/verify-access-service.py`, which checks private denial and
  public service authentication.
- `test-production-checks.py` and `test-ai-policy.py` cover the production load test, security
  scan and AI stop switch.
- `test-retention-report.py` covers failed collection and interrupted swaps of the
  [registry inventory](../operations/supply-chain-runbook.md#run-a-retention-inventory).

## Production assurance helpers

`scripts/lib/prometheus-smoke.sh` supplies the bounded Prometheus query wait and
timeout target diagnostics used by `scripts/cd/smoke-test.sh`. Run
`bash scripts/test/test-prometheus-smoke.sh` to verify delayed recovery, persistent
failure, unavailable/malformed diagnostics and timeout validation without a cluster.

`scripts/ops/render-limited-launch.py` includes the same-namespace Prometheus
scrape peer in the API ingress policy. `scripts/test/test-limited-launch.py`
asserts exact API/frontend peer selectors and ports to prevent broadening access.

- `scripts/cd/reconcile-network-policies.sh` applies only the separately rendered
  `network-policies.json`; `deploy-tunnel.sh` applies connector inputs with checksum
  annotations instead of an unconditional restart.
- `scripts/ops/configure-production-prometheus.py` stages verified kubelet TLS;
  `export-kind-kubelet-ca.sh` obtains public trust material via the registered Docker
  daemon. `scripts/ci/render-security-manifests.sh` includes synthetic production
  TLS and tunnel/policy resources in schema and security scanning.
- `scripts/lib/prometheus-targets.cjs` checks all live API replicas and fresh scrapes;
  `scripts/test/prometheus-targets.test.cjs` covers missing, stale and wrong-IP targets.
- `scripts/cd/production-recovery.sh` and `scripts/lib/production_recovery.py` maintain
  the private cluster/image recovery approval after successful runtime assurance, and
  print the applied migrations for the release pin check.
- `scripts/ops/prepare-limited-production.sh` checks production cluster identity,
  then validates and renders private launch files (`test-production-preparation.py`).
  `scripts/ops/verify-agent-isolation.py` tests the CLI worker guest boundary.
- `test-production-hardening.py` covers TLS staging, recovery mismatches and policy-only
  reconciliation.
