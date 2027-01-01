# Add another application

This repository delivers one application, the game
[autonomous_battlefield](https://github.com/twhAuto/autonomous_battlefield). This guide is the
plan for a second one, such as another game: what the two share, what the new one brings, and
which files here name the game and have to change first. Nobody has followed it yet.

## Shared and separate

| Shared by all applications | Own for each application |
| --- | --- |
| The server, the K3s machine and the cluster | A namespace |
| Kyverno, the Envoy Gateway controller and the storage class | A signing key and an image policy |
| Jenkins, its agent and the lock that lets one production job run at a time | A release pin, a delivery job and that job's credentials |
| Prometheus, Grafana, Tempo, Elasticsearch and Kibana | Alert rules and dashboards |
| | A PostgreSQL server with its own volume, logins and backup key |
| | Settings, secrets, a hostname and sign-in rules |

Applications share no database, secret or login, so a leaked login of one does not open the
other's data. Two things they do share:

- **Trust.** Every build runs as one user on one Jenkins agent and can reach production. A
  harmful build of either application can therefore affect both, whatever their credentials.
  See [the shared agent](jenkins.md#shared-ci-and-production-agent).
- **Memory, processors and disk.** Before you start, compare what the new application needs
  with [`vm.json`](../../foundation/libvirt/vm.json) and with what is free.

## What the application brings

The application keeps these in its own repository, and the scripts here read them from a
checkout. Use the same paths as the game where you can, because then less has to change here.

| What | In the game |
| --- | --- |
| Kubernetes files for its workloads, migration, route, settings, alert rules and dashboards, and what changes for a local cluster | See [Overlays](deployment.md#overlays) |
| A list of its secret settings, and rules between them | `backend/settings/environment.json`, `scripts/lib/application-rules.cjs` |
| A signed release file for each build of `main` | [Release file](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/releases.md#release-file) |
| A load scenario | `backend/test/performance/k6-smoke.js` |

## What to set up

### Images

The application's pipeline builds its images, signs them with its own Cosign key and attests
each one's contents and origin. The release file names every image by digest, never by tag.

Here, add a Kyverno policy for the new namespace with the application's image repositories and
public key, like [`verify-images.yaml.template`](../../delivery/policy/verify-images.yaml.template).
Policies apply to the whole cluster, so the policy and its registry Secret need names of their
own. With the game's names, a delivery of one application would replace the other's protection.

Delivery checks the attestations once before the cluster does. Both must ask for the same ones,
and the game's also need one for its AI settings, which another application may not have. Give
the cluster and Jenkins a registry login that can only read.

### Settings

Settings that are not secret stay in the application's own ConfigMap. What depends on the
environment, such as storage sizes, goes into a folder for the application under
[`environments/`](../../environments).

The deployment profile stays outside Git, as described in
[production setup](deployment.md#production-setup). It names the cluster, the address, the
tunnel and the backup key. The new application needs its own.

### Secrets

Production secrets are in one private file, which Jenkins holds as a file credential. Delivery
checks it against the application's list and creates one Kubernetes Secret for each group in
that list. Choose the groups so that each workload gets only what it uses.

Put the credentials in a Jenkins folder of the application's own, so that no job uses another
application's by mistake. This does not protect them from a harmful build, as described above.

### Migrations

The migration is a Kubernetes Job that runs once before the new version starts. Delivery first
writes an encrypted database dump, then runs the Job and stops if it fails.

Record migrations with Goose. The release check and the rollback read its table
`goose_db_version`: they refuse a release that is older than the database, and an automatic
rollback after the database changed.

### Data

Give the application its own PostgreSQL StatefulSet, with a volume of the class
`battlefield-retained`. Deleting the application keeps that volume. Use a separate folder and
key for its dumps, because delivery deletes the oldest dumps in the folder it writes to.

### Telemetry

| Signal | The application | Here |
| --- | --- | --- |
| Metrics | Adds the `prometheus.io/scrape`, `port` and `path` annotations to its pods | Add its namespace to the scrape job, and let Prometheus list its pods and reach their metrics port |
| Traces | Sends OTLP to the shared collector under its own service names | Allow the connection in the [network policies](access.md#network-policies) |
| Logs | Writes JSON to standard output | Add its containers to [`fluent-bit.conf`](../../services/logging-collector/fluent-bit.conf), with an index of its own |
| Alerts and dashboards | Brings files with their own names, such as `<application>-alerts.yml` | Include them in the monitoring stage, and list the alert file under `rule_files` |

### Public access

Add a hostname with its own sign-in rules, as in [production access](access.md). Only the
tunnel may reach the application's pods from outside the cluster.

## Files that name the game

| Place | What is fixed to one application |
| --- | --- |
| [`application-files.sh`](../../delivery/lib/application-files.sh) | The paths it reads from the application, the load scenario and the requests of the security scan |
| [`checkout-application.sh`](../../delivery/scripts/checkout-application.sh), [`pin-release.sh`](../../delivery/scripts/pin-release.sh) | The application's repository, and one pin in the file `release` |
| [`release_file.py`](../../delivery/lib/release_file.py) | The application's name, and the images `backend` and `frontend` |
| [`deployment-environment.sh`](../../delivery/lib/deployment-environment.sh) | The folder of the deployment profile, and the namespace |
| [`kubernetes-deployment.sh`](../../delivery/lib/kubernetes-deployment.sh), and `smoke-test.sh`, `rollback.sh` and `capture-rollback-images.sh` in `delivery/scripts` | The names of workloads, Secrets and images |
| [`k3s-delivery.py`](../../delivery/lib/k3s-delivery.py) | The namespace and the volumes whose storage it checks |
| [`render-limited-launch.py`](../../delivery/scripts/render-limited-launch.py) | The tunnel's routes and the network policies |
| [`verify-images.yaml.template`](../../delivery/policy/verify-images.yaml.template), and `apply-kyverno-policy.sh` and `verify-registry-images.sh` in `delivery/scripts` | The policy, its registry Secret, the namespace, two images and the attestation for AI settings |
| [`rehearse-k3s-delivery.py`](../../delivery/scripts/rehearse-k3s-delivery.py), [`k3s-config.py`](../../foundation/scripts/k3s-config.py) | The namespace, volumes and image that a rehearsal expects |
| [`services/infrastructure`](../../services/infrastructure) | The namespace, PostgreSQL and the Secrets |
| [`gateway.yaml`](../../services/gateway/gateway.yaml) | Routes are accepted only from the game's namespace |
| [`services/observability`](../../services/observability), [`services/logging-collector`](../../services/logging-collector) | The monitoring stack runs in the game's namespace. Metrics and logs come only from there |
| [`seed-platform.py`](../../services/scripts/seed-platform.py) | One job for each purpose, all in the folder `battlefield-platform` |

These values stay where they are until a second application exists. Only then is it clear
which of them really differ. Collect those in one file per application under `environments/`.

## Order of work

1. Move the values above into a file for the game, and change nothing else. The rendered
   manifests must stay identical, and one delivery of the live release must pass.
2. Move the monitoring stack into a namespace of its own, because it then serves two
   applications. Its volume does not move by itself; decide first whether to keep its history.
3. Add the new application's file, and run it on a local cluster.
4. Adapt the rehearsal to the new application and to the moved monitoring stack, then
   [rehearse its delivery](k3s-delivery.md#disposable-delivery-rehearsal) on a temporary cluster.
5. Create its credentials and its job. Deploy the first release by hand with
   [`deploy.sh`](../../delivery/scripts/deploy.sh) and its verified images. This creates the
   database and runs the migrations. The job cannot do it, because it refuses a database that
   has no migration yet; keep that check.
6. [Activate public access](deployment.md#activate-public-access), because delivery signs in
   through the public address to check the release.
7. Start the job by hand until a delivery succeeds, or ends as unstable because only a
   monitoring or worker check failed. From then on, a changed pin starts it. Check that the
   game's pods did not restart.
