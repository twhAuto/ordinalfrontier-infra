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
| Ubuntu host foundation | [`foundation/scripts/server.sh`](../../foundation/scripts/server.sh) → `foundation/ansible/site.yml` | `battlefield-platform/host` (`services/jenkins/Jenkinsfile.platform`) | [Server bootstrap](../operations/server-bootstrap.md), [platform jobs](../operations/platform-jobs.md) |
| Jenkins | `server.sh ci-*` → `services/scripts/ci-bootstrap.py`, `foundation/ansible/ci.yml` | None; runs outside Jenkins | [CI bootstrap](../operations/ci-bootstrap.md) |
| K3s VM | `foundation/scripts/vm.py` → `foundation/libvirt` (Terraform) | `battlefield-platform/vm` (`Jenkinsfile.vm`) | [K3s VM](../operations/k3s-vm.md) |
| K3s platform | `foundation/scripts/k3s.py` → `foundation/ansible/k3s.yml`, `foundation/k3s/` | `battlefield-platform/k3s` (`Jenkinsfile.k3s`) | [K3s platform](../operations/k3s-platform.md) |
| Application delivery | [`delivery/scripts/check-release.py`](../../delivery/scripts/check-release.py), `deploy.sh`, `smoke-test.sh`, `rollback.sh` | `battlefield-platform/delivery` (`Jenkinsfile.delivery`) | [Release pin](../operations/jenkins.md#release-pin), [deployment](../operations/deployment.md), [K3s delivery](../operations/k3s-delivery.md) |
| Production monitoring | `services/scripts/observability.py` → `services/scripts/observability.sh` | `battlefield-platform/observability` (`Jenkinsfile.observability`) | [Observability operations](../operations/observability.md#change-production-monitoring) |
| CLI worker VM | `foundation/scripts/cli-vm.py` → `foundation/ansible/cli-vm.yml` | None | [CLI VM platform](../operations/cli-vm-platform.md) |
| CLI worker services | `server.sh cli-*` → `foundation/scripts/cli-bootstrap.py`, `foundation/ansible/cli.yml` | None | [CLI bootstrap](../operations/cli-bootstrap.md) |
| CLI worker repair and upgrade | `foundation/scripts/cli-worker.py` | `battlefield-platform/cli` (`Jenkinsfile.cli`) | [CLI worker operations](../operations/cli-worker.md) |
| Cloudflare tunnel, DNS and Access | `foundation/scripts/cloudflare.py` → `foundation/ansible/cloudflare.yml` | None | [Cloudflare platform](../operations/cloudflare-platform.md) |
| Local HTTPS and retained CA | `foundation/scripts/https.py` → `foundation/ansible/https.yml` | None | [Local HTTPS](../operations/local-https-platform.md) |

Application delivery never runs host, VM, K3s, monitoring, CLI, Cloudflare or HTTPS
provisioning; it only runs read-only CLI worker and monitoring checks. Those are
reviewed, operator-started workflows that coordinate with production rollout through the
shared host operator lock (`foundation/scripts/operation-lock.py`).

## The game's files

Scripts look for the game's files and Git history in the checkout that
`BATTLEFIELD_APPLICATION_DIR` names, an absolute path.
[`application-files.sh`](../../delivery/lib/application-files.sh) lists the game's Kubernetes
folders and combines them with those here before a deployment renders them. No script here
may name a model, a player role or a part of the game: read the value from the game's
settings, or put the code in the game.

## Delivery code

[`services`](../../services) contains the Kustomize resources that both environments share.
The [Kind](../../environments/local) and [K3s](../../environments/production) overlays each
build on them and on the game's, and hold only what differs; see [Overlays](../operations/deployment.md#overlays). The Kind overlay serves the
[local monitoring stack](../operations/observability.md#run-the-local-stack) and the retained
recovery profile.

`delivery/scripts/deploy.sh`, `smoke-test.sh` and `rollback.sh` are the driver-neutral
entry points the delivery job uses: `capture-rollback-images.sh` records the running
images before rollout and `rollback-on-failed-verification.sh` decides whether a
failed smoke test may call `rollback.sh`. `delivery/lib/kubernetes-deployment.sh`
stages the selected overlays, `delivery/lib/k3s-delivery.py` performs read-only K3s
platform and retained-volume checks, and `delivery/lib/production_recovery.py` binds
verified images to the applied migration ledger. `delivery/lib/deployment-components.sh`
parses `DEPLOY_COMPONENTS`, which limits a deployment to part of the system.
`services/scripts/observability.py` plans, applies and checks production monitoring; it
rolls out through `services/scripts/observability.sh`, which shares the deployment library, and
checks through `smoke-test.sh monitoring`.

`delivery/scripts/check-release.py` checks the [pinned release](../operations/jenkins.md#release-pin)
and writes its images as settings for `deploy.sh`, and `delivery/scripts/pin-release.sh` opens the
pull request that changes the pin.

## Tests

`scripts/test/test-infra.sh` runs the offline suites, most through
`test-server-bootstrap.sh`, with stand-ins for real systems. Where privileged behavior
matters, an opt-in rehearsal runs only against a disposable, identity-bound VM or cloud
fixture. Test names below live in `scripts/test/`.

| Workflow | Key helpers | Offline tests | Disposable rehearsal |
| --- | --- | --- | --- |
| Host foundation | `foundation/scripts/server.py`, `control-tools.py`, `inspect-host.py`; `foundation/ansible/site.yml` | `test-server-bootstrap.sh`, `test-data-storage.py` | `foundation/scripts/rehearse-server.py` with `scripts/test/rehearse-server-guest.py`; `rehearse-data-storage.py` |
| Jenkins | `services/scripts/ci-bootstrap.py`, `ci-runtime.py`; `foundation/ansible/ci.yml`; `services/jenkins/` lock, JCasC and Job DSL | `test-ci-bootstrap.py` | `scripts/test/run-ci-bootstrap-rehearsal.py` |
| Platform jobs | `foundation/scripts/platform.py`, `operation-lock.py`; `services/scripts/setup-platform.py`, `seed-platform.py`; `foundation/ansible/callback_plugins/battlefield_report.py` | `test-platform.py` | — |
| K3s VM | `foundation/scripts/vm.py`, `vm-policy.py`, `vm-tools.py`, `vm-state.py`; `foundation/libvirt` | `test-vm.py`, `check-vm-terraform.py` | `foundation/scripts/rehearse-vm.py` with `scripts/test/rehearse-vm-guest.py` |
| K3s platform | `foundation/scripts/k3s.py`, `k3s-config.py`; `foundation/ansible/k3s.yml` | `test-k3s.py` | `foundation/scripts/rehearse-k3s.py` with `scripts/test/k3s-registry-fixture.py` |
| K3s delivery | `delivery/scripts/deploy.sh`; `delivery/lib/k3s-delivery.py`, `production_recovery.py` | `test-k3s-delivery.py`, `test-k3s-delivery-rehearsal.py` | `delivery/scripts/rehearse-k3s-delivery.py` |
| Image checks | `delivery/scripts/verify-registry-images.sh`, `apply-kyverno-policy.sh`; `delivery/policy/verify-images.yaml.template` | `test-registry-verification.sh`, `test-kyverno-policy.py`, `test-image-rejection.py` | `scripts/test/rehearse-image-admission.py` |
| CLI worker VM | `foundation/scripts/cli-vm.py`; `foundation/ansible/cli-vm.yml`; `foundation/agent-vm/*.xml` | `test-cli-vm.py` | `foundation/scripts/rehearse-cli-vm.py` with `scripts/test/rehearse-cli-vm-guest.py` |
| CLI worker services | `foundation/scripts/cli-bootstrap.py`; `foundation/ansible/cli.yml`; `foundation/scripts/render-agent-vm-host.py` | `test-cli-bootstrap.py`, `test-agent-vm-host.py` | `scripts/test/run-cli-bootstrap-rehearsal.py` with `rehearse-cli-bootstrap.py` |
| CLI worker repair | `foundation/scripts/cli-worker.py`; `foundation/scripts/run-cli-worker.sh` | `test-cli-worker.py` | — |
| Cloudflare | `foundation/scripts/cloudflare.py`; `foundation/ansible/cloudflare.yml` | `test-cloudflare.py` | `foundation/scripts/rehearse-cloudflare.py` (idle cloud fixture) |
| Local HTTPS | `foundation/scripts/https.py`, `https-runtime.py`; `foundation/ansible/https.yml` | `test-local-https.py` | `foundation/scripts/rehearse-https.py` with `scripts/test/rehearse-https-guest.py` |

`test-image-rejection.py` is the exception to the stand-ins: real Cosign checks images that
`signed_images.py` signs with throw-away keys in a local registry container. Only the public
transparency log is replaced, by `transparency-log.cjs`. What the two tests of bad images prove is in
the [supply-chain runbook](../operations/supply-chain-runbook.md#refused-images).

The other suites cover the delivery scripts and the production checks. Three things to know
when you change a file here:

- `test-repository-rules.py` applies to every file: images are pinned by digest, a container
  declares each port once, and automation names no part of the game. It also checks that the
  links in the game's alerts lead to a section of the
  [incident runbooks](../operations/incident-runbooks.md), so renaming one there needs a change
  in the game.
- An overlay change needs `test-kind-deployment.sh`, which renders the real manifests with
  Langfuse on and off.
- Delivery starts the load test and the security scan, so a change to them needs
  `test-production-checks.py`.

## Production assurance helpers

`delivery/lib/prometheus-smoke.sh` supplies the bounded Prometheus query wait and
timeout target diagnostics used by `delivery/scripts/smoke-test.sh`. Run
`bash scripts/test/test-prometheus-smoke.sh` to verify delayed recovery, persistent
failure, unavailable/malformed diagnostics and timeout validation without a cluster.

`delivery/scripts/render-limited-launch.py` lists the
[connections between pods](../operations/access.md#network-policies) that production allows.
`scripts/test/test-network-policies.py` compares the list with the labels, ports, Services and
scrape annotations in the manifests, because a wrong label refuses a connection without an
error. `scripts/test/rehearse-network-policies.py` measures every connection between stand-in
pods on K3s in a disposable container, and whether a new pod gets through with the migration's
restart rule; run it after a change to the list or to the K3s version:

```bash
BATTLEFIELD_APPLICATION_DIR=<application checkout> \
  "$(./foundation/scripts/server.sh tools)/python" scripts/test/rehearse-network-policies.py
```

- `delivery/scripts/reconcile-network-policies.sh` applies only the separately rendered
  `network-policies.json`; `deploy-tunnel.sh` applies connector inputs with checksum
  annotations instead of an unconditional restart.
- `services/scripts/configure-production-prometheus.py` stages verified kubelet TLS;
  `export-kind-kubelet-ca.sh` obtains public trust material via the registered Docker
  daemon. `scripts/ci/render-security-manifests.sh` includes synthetic production
  TLS and tunnel/policy resources in schema and security scanning.
- `delivery/lib/prometheus-targets.cjs` checks all live API replicas and fresh scrapes;
  `scripts/test/prometheus-targets.test.cjs` covers missing, stale and wrong-IP targets.
- `delivery/scripts/production-recovery.sh` and `delivery/lib/production_recovery.py` maintain
  the private cluster/image recovery approval after successful runtime assurance, and
  print the applied migrations for the release pin check.
- `delivery/scripts/prepare-limited-production.sh` checks production cluster identity,
  then validates and renders private launch files (`test-production-preparation.py`).
  `foundation/scripts/verify-agent-isolation.py` tests the CLI worker guest boundary.
- `test-production-hardening.py` covers TLS staging, recovery mismatches and policy-only
  reconciliation.
