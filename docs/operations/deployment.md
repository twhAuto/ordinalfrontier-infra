# Application deployment

Application delivery uses `deploy.sh`, `rollback.sh` and `smoke-test.sh` in
`delivery/scripts/`. The registered environment's driver selects the manifests and
cluster checks: production runs on K3s, and development on Kind. This page explains
delivery and production setup; the linked guides own the other procedures.

| Task | Start here |
| --- | --- |
| Register a target and configure its private inputs | [Production setup](#production-setup) |
| Deploy or troubleshoot development Kind | [Local Kubernetes deployment](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/local-kubernetes.md) |
| Prepare public production access | [Production access](access.md) |
| Deliver to K3s or move production to a new cluster | [K3s delivery](k3s-delivery.md) |
| Understand the pipeline, rollback and recovery records | [Jenkins production delivery](jenkins.md#production-delivery) |
| Coordinate host, VM and platform operations with delivery | [Platform jobs](platform-jobs.md#plan-apply-and-verify) |
| Assess the AWS reference | [Moving to AWS](#moving-the-deployment-to-aws) |

PostgreSQL remains the durable queue in every environment; see the
[system context](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/architecture/system-architecture.md#2-system-context).
Production migrations create, inspect and encrypt a database backup before applying SQL,
production smoke checks authenticate with the
[CI service identity](access.md#ci-service-identity), and rollback records include
the applied migration versions, so a changed ledger requires reviewed database
recovery before an automatic image rollback. Before enabling production delivery
on a new or rebuilt environment, complete the
[shared agent setup](jenkins.md#shared-ci-and-production-agent) and
[trusted kubelet monitoring](observability.md#production-kubelet-tls). Run
the [checks](../../README.md#checks) before opening a deployment PR.

## Production setup

The [configuration model](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/architecture/configuration.md) owns file layouts,
credential precedence, environment identity and Secret boundaries.

Production runs on K3s; configuration setup does not launch it publicly.
Register the cluster with [K3s registration](k3s-delivery.md#prepare-a-separate-registration).
A profile without `BF_DRIVER` still selects the Kind driver; only the retained
recovery profile from before the K3s move uses it, so do not register new Kind
production profiles.

Create the private production `.env` from the shared template and fill in its own
database and provider credentials. Use `BATTLEFIELD_AUTH_MODE=cloudflare`,
Access issuer/audience/public origin and role assignments. Production rejects
development login modes. Use distinct, randomly generated worker and MCP capability secrets of at least
32 bytes; values copied from `.env.example` are rejected.
Keep provider availability false until intentionally configured; CLI availability
requires verified isolation.

The API, the engine and the AI gateway each need a
[database login of their own](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/architecture/database.md#deployment-and-access).
A script of the game writes the missing ones into the file, with random passwords, and
prints only their names. The next delivery creates them in PostgreSQL:
```bash
"$BATTLEFIELD_APPLICATION_DIR/scripts/dev/add-database-logins.cjs" path/to/.env
```

Add `BF_TUNNEL_ID`, `BF_TUNNEL_CREDENTIALS_FILE=tunnel-credentials.json`,
and a digest-pinned `BF_TUNNEL_IMAGE` to production `deployment.env`.
Install this application's tunnel credential JSON at that relative path.
Validate application configuration and tunnel rendering without public activation:
```bash
./delivery/scripts/prepare-limited-production.sh
```

The Jenkins delivery job uses verified registry image digests and the production
profile on its agent. Jenkins holds the registry, signing, Access service-token,
stage-scoped kubeconfig and production `.env` credentials, but no separate database
credential. For a change only to production `.env`, follow
[production application configuration](jenkins.md#production-application-configuration).
Deployment extracts auth settings into a private temporary file while keeping
`BATTLEFIELD_AUTH_SECRET_FILE` pointed at the production `.env`, so
child policy-installation commands can repeat environment identity checks.

### Activate public access

Tunnel activation is a separate, explicit operation:
```bash
./delivery/scripts/deploy-tunnel.sh
```
It validates production settings, generates resources temporarily, updates the
tunnel Secret, and rolls the connector only when its config, credentials, or image
changes. NetworkPolicies reconcile independently during production CD, and normal
application deployments do not activate public access. See [production access](access.md) for network and
Access requirements.

### Other managed credentials and validation

Production smoke checks use an enrolled Access service identity with read-only
permissions. Keep only its
`BATTLEFIELD_ACCESS_CI_CLIENT_ID` in the application `.env`; the Client Secret stays
in the Jenkins service credential; see the [CI service runbook](access.md#ci-service-identity).
Database migration backups and verified image rollback stay enabled.
Failure drills still require a separately registered disposable dev cluster,
matching UID and explicit acknowledgement; production is forbidden.

Production monitoring requires `BF_KUBELET_CA_FILE` in `deployment.env`; see
[trusted kubelet certificates](observability.md#production-kubelet-tls). Successful
Jenkins deployments maintain a private `recovery.json` beside that profile. It is
bound to the registered cluster UID, exact verified image pair and applied Goose
migration versions, and is not an application Secret or a credential to copy into
Git.

For managed-player configuration and Secret ownership, see
[the configuration model](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/architecture/configuration.md#optional-managed-players)
and [Player invitations](player-invitations.md).

## Changes to battle rules

A release that changes how battles are played needs an empty battle queue before it is
deployed or rolled back. Its pull request says so. Follow
[the game's steps](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/releases.md#changes-to-battle-rules) first.

## Overlays

Application manifests use Kustomize. Both environments build on one shared base, and
neither builds on the other:

```text
This repository
├── services/
│   ├── infrastructure/     Namespace, PostgreSQL and staged Secrets
│   ├── observability/      Composed metrics and logging backends
│   │   ├── prometheus/     Metrics collection
│   │   ├── kube-state-metrics/  Namespaced Kubernetes object state
│   │   ├── grafana/        Metrics UI, dashboard provisioning and the cluster dashboard
│   │   ├── otel-collector/ OTLP trace receiver
│   │   ├── tempo/          Trace storage
│   │   ├── elasticsearch/  Persistent log storage
│   │   ├── kibana/         Logging UI and data-view provisioning
│   │   └── collector-rbac/ Collector access to application pod metadata
│   ├── logging-collector/  Node log collector and isolated namespace
│   └── gateway/            Envoy Gateway with the monitoring routes
└── environments/
    ├── local/              Kind: storage classes and sizes, no Ingress
    └── production/         K3s: retained storage, no Ingress

The game: infra/deploy/
├── base/
│   ├── migration/          One-shot schema migration Job
│   ├── application/        Workloads, Services, Ingress, HPA, and PDBs
│   ├── application-monitoring/  The application's alert rules and dashboards
│   ├── application-route/  The application's hostname route
│   └── application-settings/  The application's non-secret settings
└── overlays/local/         Kind: its migration and application stages
```

Before rendering, a deployment copies both parts into one temporary folder, each at its own
path, and moves the game's local stages into `environments/local`.

Each overlay has one folder per deployment stage, even where it changes nothing. A
value that differs between environments belongs in both overlays, not in the base.
[K3s delivery](k3s-delivery.md#deliver-and-verify) describes the settings that the
production delivery adds while staging.

The base contains standard Kubernetes resources. Provider-specific annotations,
resource identifiers, and secret integrations belong in environment overlays. The
AWS column below describes the intended mapping, not a verified deployment.

| Portable Kubernetes resource | Local implementation | AWS implementation |
| --- | --- | --- |
| Container image | Image loaded into `kind` | Image pushed to ECR |
| API and engine | `Deployment` | The same `Deployment` on EKS |
| Internal networking | `Service` DNS | The same `Service` DNS on EKS |
| Database | PVC-backed development PostgreSQL | RDS PostgreSQL |
| Database credential | Uncommitted local Secret | Secrets Manager integration |
| Public access | Loopback-only Envoy Gateway | ALB-backed Ingress |
| Non-secret settings | `ConfigMap` | The same `ConfigMap`, with an overlay if needed |

Kustomize is included in `kubectl`. Infrastructure staging uses Python 3 with
PyYAML to [resolve model profiles](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/architecture/configuration.md#configuration-sources).
Most stages combine files of both repositories, and the infrastructure stage also needs
private secret files, so they do not render directly from a checkout. To review a change,
run `./scripts/ci/render-security-manifests.sh` with `BATTLEFIELD_APPLICATION_DIR` set as for
the [checks](../../README.md#checks). It prints the manifests of both environments, with
stand-ins for the secrets.

Application delivery uses Kustomize, not an application Helm chart; keep changes in
the owning base or overlay and validate their rendered manifests. The optional
[Langfuse service](langfuse.md) has its own Helm installation.

## Image identity

Production runs verified `repository@sha256:...` references from GHCR, taken from the
[pinned release](jenkins.md#release-pin). The game owns
[versions, tags and image names](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/releases.md#versions-and-image-names).

## Deployment components

`DEPLOY_COMPONENTS` limits a deployment.

Supported components are `infrastructure`, `migration`, `backend`, `frontend`,
`application`, `observability`, `gateway`, and `network-policy`. Selecting `backend`
also runs the migration gate and applies the application overlay; selecting
`frontend` also applies the application overlay. `all`, the default, deploys
everything and `none` exits without changing the cluster. In production, `all` leaves
monitoring out and an explicit `observability` is refused, because
[monitoring has its own job](observability.md#change-production-monitoring). Empty
entries, trailing commas, whitespace, and unknown names are rejected. Deployment scratch
space contains only selected overlays and their dependencies; local secret files are
staged explicitly only when infrastructure is selected.

The delivery job selects everything except monitoring for every release.
[Image reuse](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/releases.md#image-reuse) describes which images a `main` build makes.

The selected components have these deployment effects:

| Component | Kubernetes action |
| --- | --- |
| `infrastructure` | Apply namespace configuration, Secret, and PostgreSQL; wait for PostgreSQL rollout. |
| `migration` | Recreate the migration Job with the selected or currently deployed backend image and wait for completion. |
| `backend` | Load the backend image into kind; automatically includes `migration` and `application`. |
| `frontend` | Load the frontend image into kind; automatically includes `application`. |
| `application` | Apply API, engine, agent, internal AI gateway, frontend, Services, network policy, autoscaling, and disruption-budget resources; wait for application rollouts. |
| `observability` | Apply Prometheus, kube-state-metrics, Grafana, Fluent Bit, Elasticsearch, Kibana, dashboards, data views, recording rules, and alerts; wait for readiness. |
| `gateway` | Apply Envoy Gateway routes and wait for the local Gateway to become programmed. |
| `network-policy` | Reconcile the production [network policies](access.md#network-policies) without image builds or a tunnel restart. |
| `all` | Execute every action above, except `observability` in production. |
| `none` | Exit without changing Kubernetes. |

Every nonempty production deployment reconciles ingress policies before application rollout;
explicit `network-policy` selection performs that reconciliation without application
rollouts. The tunnel itself is activated separately.

`delivery/scripts/deploy.sh` composes temporary Kustomize overlays with the selected
backend and frontend tags, leaving the tracked portable manifests unchanged. An unchanged
component retains its currently deployed tag. Because the local Deployments use
`imagePullPolicy: IfNotPresent`, Kubernetes uses commit-addressed images loaded
into the `kind` node rather than an external registry.

The [tooling guide](../developer/tooling-guide.md#delivery-code) describes the scripts and
libraries behind these commands.

## Verified registry delivery

The registered environment selects Kind or K3s. These image and provenance checks
apply before delivery; they do not provision a cluster.

Registry-backed delivery uses full digest inputs:

```bash
DEPLOY_ENV=production IMAGE_SOURCE=registry \
BACKEND_IMAGE_REF='ghcr.io/twh09/autonomous-battlefield-backend@sha256:…' \
FRONTEND_IMAGE_REF='ghcr.io/twh09/autonomous-battlefield-frontend@sha256:…' \
./delivery/scripts/deploy.sh
```

The admission policy derives its repository patterns from the same
`REGISTRY_NAMESPACE`, `PUBLISHED_BACKEND_IMAGE`, and `PUBLISHED_FRONTEND_IMAGE`
settings used by publication. During rollout, `deploy.sh` supplies the
resolved backend/frontend digest references through `POLICY_BACKEND_IMAGE_REF`
and `POLICY_FRONTEND_IMAGE_REF`; this keeps preserved images covered during a
partial rollout. Standalone policy installation uses the configured repository
defaults when those references are absent. Inputs are validated before policy
installation. Each repository receives separate tag and digest patterns, so a
similarly prefixed repository name does not accidentally match. See
[Kyverno image-reference
matching](https://kyverno.io/docs/policy-types/cluster-policy/verify-images/overview/).

The production resolver requires `ENFORCE_SUPPLY_CHAIN_POLICY=1` and installs the
Jenkins-managed image verification policy. On Kind, the helper also installs the
pinned Kyverno controller using server-side apply, avoiding the client-side
annotation size limit on its CRDs. On K3s, the platform owns the controller;
application delivery does not install or replace it. Both paths wait for admission
controller availability and report pod, Deployment, and log diagnostics on failure.

For private GHCR verification, the temporary Docker authentication becomes a
`battlefield-ghcr` pull Secret in the `kyverno` namespace, referenced by the policy.
Cosign publishes OCI 1.1 referrers for promotion and legacy digest-tag signature
and attestation mirrors for Kyverno 1.15 discovery. Both cover the same digest and
use the same key.

Publication and GHCR delivery use `cosign verify --new-bundle-format=false` to
check the full-commit `revision` in the legacy signature. Cosign 3.0.2 modern
bundle signatures omit this annotation; their summarized output has
`optional: null` and cannot satisfy the reused-image revision check. Attestations
still use modern verification. If a configuration-only rollout reports a missing
revision annotation, use the corrected verifier; do not bypass verification or
invent a revision. Images with the published legacy mirror need no rebuild.
Unsigned Kind development through `IMAGE_SOURCE=local` is not promotion evidence.

## Runtime requirements

- Run migrations once through a Kubernetes `Job` using the existing
  `server -migrate` mode. Never let every API replica race to migrate.
- Pass an explicit configuration path in containers, for example
  `-config /etc/battlefield/config.yaml`.
- Scenarios, rulesets and content libraries are embedded in the server binary
  (`backend/gamedata`). The base ConfigMap still sets the retired
  `api.scenarioCatalogPath: /app/scenarios` and `api.rulesetCatalogPath:
  /app/rulesets`: images built before embedding resolve a missing path beside
  `/etc/battlefield/config.yaml`, so an image-only rollback to one would otherwise
  fail to load its catalog. Current binaries accept only those two values; remove
  the keys once no rollback target predates `backend/gamedata`.
- Use `/startupz`, `/livez`, and `/readyz` for startup, liveness, and readiness
  respectively. The API serves them on port 8080 and the engine on port 8081.
- Startup remains unavailable until PostgreSQL and application initialization
  complete. Liveness is process-only. Readiness checks PostgreSQL and becomes
  unavailable before graceful shutdown; engine readiness also checks its worker, and
  API readiness with Cloudflare Access also waits for its first
  [signing keys](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/architecture/system-architecture.md#access-identity-roles-and-owners).
- The API and engine expose lifecycle endpoints before connecting and retry
  transient PostgreSQL startup failures. Invalid configuration still fails
  immediately.
- Frontend Nginx resolves the API Service at request time, so temporary absence
  of the API DNS record does not prevent the frontend container from starting.
- Set `terminationGracePeriodSeconds` longer than each process's shutdown deadline.
  API and engine timeouts come from their configuration; the agent currently
  waits up to 20 seconds for its health server and in-flight jobs. Check the
  workload manifest whenever changing these timeouts.
- The engine can have multiple replicas because work is claimed through durable
  database leases. Each pod still requires a unique worker identity; its pod
  name or UID can be injected with the Downward API.
- Account for database-pool multiplication. Each replica currently permits up
  to ten connections, so the total possible connections grow with every API and
  engine pod.
- Keep database addresses out of Git, image layers, ConfigMaps, logs, and command
  examples containing real credentials.
- Production requires Cloudflare Access identity verification; follow the
  [production access runbook](access.md). Password/cookie authentication is only for
  explicit development mode. In that mode, keep the administrator password and
  signing secret out of Git, images, ConfigMaps, and examples; replicas share the
  signing secret, and HTTPS development uses `BATTLEFIELD_AUTH_COOKIE_SECURE=true`.

## Moving the deployment to AWS

The [AWS reference environment](../../foundation/aws/README.md) owns provisioning,
account prerequisites and production-readiness limits. Reuse tested images and
base resources; follow [AWS promotion limits](jenkins.md#aws-promotion-limits)
when copying verified GHCR images and their OCI referrers to ECR.

## Reference documentation

- [Kustomize with `kubectl`](https://kubernetes.io/docs/tasks/manage-kubernetes-objects/kustomization/)
- [Kubernetes probes](https://kubernetes.io/docs/concepts/workloads/pods/probes/)
