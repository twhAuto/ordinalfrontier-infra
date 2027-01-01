# Jenkins operations

This guide administers the registered CI server: its controller, jobs, agent,
credentials and GitHub integration, and production delivery.
Contributors who want to know what a PR build runs, or how to reproduce it
locally, should read [continuous integration](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/ci.md).

Related guides own the surrounding procedures:

- [Server bootstrap](server-bootstrap.md): the Ubuntu host foundation and
  credential import. It can run from WSL before Jenkins exists.
- [CI bootstrap](ci-bootstrap.md): installing, adopting or restoring the
  controller and agent, including pinned versions.
- [Platform jobs](platform-jobs.md): the manual `battlefield-platform` host, VM,
  K3s and CLI jobs, and how the jobs in that folder are installed.

## Controller

The production Jenkins controller runs on the registered server (see
[registered facts](server-rebuild-contract.md#registered-facts)), port `8080`. Its state persists under `/var/lib/jenkins`, and the native service starts
at boot. Routine diagnostics:

```bash
sudo systemctl status jenkins
sudo journalctl -u jenkins --since today
```

Install, adopt or restore the controller only through the external
[CI bootstrap workflow](ci-bootstrap.md) from a registered operator session. Never
run controller maintenance from a Jenkins job or improvise installation over
retained controller state. A restore needs the complete matching Jenkins home,
including its keys and credential stores. Use the
[reviewed maintenance and recovery procedure](ci-bootstrap.md#maintenance-backup-and-failure-recovery)
for changes that can stop the controller.

The controller's plugins are pinned in
[`services/jenkins/controller-lock.json`](../../services/jenkins/controller-lock.json),
and platform jobs add the pins in
[`services/jenkins/platform-plugins.json`](../../services/jenkins/platform-plugins.json).
Keep Jenkins core and plugins patched through a reviewed pin and compatibility
change; ordinary adoption preserves existing identities.

## Jobs

CI bootstrap seeds the repository and assurance jobs with Job DSL. New jobs start
**disabled** until an operator enables them after reviewing their credentials and
target. Bootstrap never re-seeds an existing job, so when a job definition changes,
such as a moved Jenkinsfile or different PR discovery, update that job's
configuration by hand to match it.

| Job | Definition | Trigger | Purpose |
| --- | --- | --- | --- |
| `autonomous-battlefield` (Multibranch) | [`repository.groovy`](../../services/jenkins/repository.groovy), `Jenkinsfile` | Periodic repository scan every 2 minutes | PR verification for PRs into `dev` or `main`, and the release build of `main` |
| `battlefield-assurance` | [`assurance.groovy`](../../services/jenkins/assurance.groovy), `infra/jenkins/Jenkinsfile.assurance` on trusted `main` | Manual only | Modes `offline`, `failure-drills` and `provider-eval` |
| `battlefield-platform/delivery` | [Platform jobs](platform-jobs.md) | Check of the [release pin](#release-pin) every 2 minutes, or manual | Deployment of the pinned release to production |
| `battlefield-platform/load` | [Platform jobs](platform-jobs.md) | Manual only | [Load test](#production-k6-and-zap) of production |
| Other `battlefield-platform/*` | [Platform jobs](platform-jobs.md) | Manual only | Reviewed host, VM, K3s, CLI worker and monitoring plan/apply/verify |
| `ordinalfrontier-infra` (Multibranch) | [`seed-pull-request-job.py`](../../services/scripts/seed-pull-request-job.py), [`Jenkinsfile`](../../Jenkinsfile) | Periodic repository scan every 2 minutes | [Checks of pull requests](#pull-requests-of-this-repository) in this repository |

The platform jobs and `ordinalfrontier-infra` read this repository. The other two read
`autonomous_battlefield`.

### Repository job

The Multibranch job uses the `github-app-battlefield` credential and builds only
`main` and `PR-N` heads. It discovers PRs only from branches in this repository,
never from forks. It merges each origin PR with its current target, and it
excludes branches that are also filed as PRs. Pushes to `dev` and work branches
therefore build nothing. A merged `dev` head is covered by its PR's last build when
`git rev-parse MERGE^{tree}` equals `git merge-tree --write-tree TARGET HEAD`, where
`MERGE` is the merge commit on `dev` and `TARGET` and `HEAD` are the commits named in
that build's
`Merging remotes/origin/dev commit TARGET into PR head commit HEAD` console line.

GitHub cannot reach Jenkins on the private network, so there is no webhook; the
periodic scan discovers new PRs and commits. Run **Scan Repository Now** on the job
to pick up a change sooner. Add a webhook only after Jenkins has an authenticated,
HTTPS-protected address that GitHub can reach.

A scan builds a PR when it first appears and whenever its head commit changes; a
newer target-branch commit alone starts no build. A PR that conflicts with its
target gets no `PR-N` job until the conflict is resolved and a scan runs, so check
the PR's mergeability before looking for a missing build. To rebuild without a new
commit, use **Build with Parameters** on the `PR-N` job (a plain build request is
rejected because the job takes parameters); the rebuild reuses the previous build's
revisions. Before treating a green build as evidence, compare the revision it built
with the current PR head and target tip.

Each `PR-N` child job numbers its builds independently, and the `Jenkinsfile`
keeps the last 20 builds of each active job. Closed PRs become orphaned child jobs,
which are kept for 30 days, up to 20 items. After that, a scan deletes the job;
GitHub keeps the check result, but its Jenkins link stops working.

### Pull requests of this repository

Jenkins checks pull requests into `dev` and `main`. Work goes into `dev` first. It has no
ruleset, so a branch need not be up to date to merge and the result there is advisory. Jobs
that change production read `main`, so they use a change only after a pull request from `dev`
to `main`. The `main` ruleset requires a passing `Jenkins` check on a branch that is up to date
with it. After that pull request merges, bring `dev` up to date, so that the next one is not
behind:

```bash
git fetch origin
git switch --detach origin/dev
git merge origin/main
git push origin HEAD:dev
```

`ordinalfrontier-infra` stands outside the `battlefield-platform` folder, because a pull
request can edit the `Jenkinsfile` it runs and must not reach the folder's credentials. It
builds only branches of this repository, never forks. The builds still
[share one server with production](#shared-ci-and-production-agent).

A file that both repositories hold belongs to this one. The build therefore deletes such files
from its checkout of the game before it runs the checks, so a script here that still reads the
game's copy fails.

To create the job, or to update it after a change to its definition, give the Jenkins GitHub
App access to this repository, put an API token of a Jenkins administrator in a private file,
and open a tunnel to Jenkins in one terminal:

```bash
ssh -N -L 8080:127.0.0.1:8080 <operator>@<host>
```

Then run this in another. It starts no build, and stops if somebody else made a job with the
same name:

```bash
python3 services/scripts/seed-pull-request-job.py --token-file /absolute/private/path
```

### Assurance job

Run `battlefield-assurance` on demand; it has no schedule because production is
not kept running. The `offline` mode runs the security and policy checks, a
two-minute fuzz run and the deterministic AI evaluations. The other modes require
explicit bounds.

#### AWS promotion limits

[`promote-to-ecr.sh`](../../delivery/scripts/promote-to-ecr.sh) copies verified image subjects
and their evidence to ECR. No job runs it, and it does not choose a release itself: set
`BUILD_IMAGES_FILE` to the `images.env` of the successful build to copy. Do not treat a
file left by an earlier run as the selected release.

The [AWS reference](../../foundation/aws/README.md) provisions infrastructure only; an
application overlay, workload secret integration and account-specific deployment
verification are still required. AWS promotion also needs an assumed agent role
or another short-lived AWS credential source; never store long-lived access keys
in the repository.

## Agent

[CI bootstrap](ci-bootstrap.md#managed-scope-and-preserved-state) owns the
persistent inbound WebSocket agent `battlefield-local`, its enrollment secret,
tools and operator user service. The node has four executors and the
`battlefield-production` label, which PR verification, `main` builds, delivery and
assurance all use; the controller has zero executors. Its remote root is the
operator's `~/jenkins-agent`.

Inspect the agent as the registered operator:

```bash
systemctl --user status jenkins-agent
journalctl --user -u jenkins-agent --since today
```

Adoption preserves the node's enrollment secret and service configuration. If an
identity is exposed or lost, use reviewed credential recovery and repeat bootstrap
verification. Do not recreate the node or overwrite its service after a reboot;
matching controller and agent state must be restored together.

### Requirements

- Git, and a Go toolchain compatible with [`backend/go.mod`](https://github.com/twhAuto/autonomous_battlefield/blob/main/backend/go.mod).
- GCC and the C development toolchain required by `go test -race`.
- Node.js 24 and npm, with Playwright's Linux browser libraries installed once by
  `npx playwright install-deps chromium`. CI does not attempt privileged package
  installation.
- The `bubblewrap` package, which gives the
  [browser tests](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/ci.md#browser-tests-and-reports) their own network.
  They fail without it.
- Python 3.12–3.14 for the deployment regression tests. The first run of each
  pinned runtime and Python minor version needs PyPI; it installs and caches
  checksum-verified dependencies, and later runs do not contact PyPI.
  `./foundation/scripts/server.sh tools` can prewarm the cache. Keep it persistent: an
  unavailable uncached runtime fails the gate rather than skipping the checks.
- Docker on the same host as the agent, with permission to use the daemon.
- `kubectl`, `kind`, `curl`, and the AWS CLI for optional promotion.
- The `battlefield-production` kubectl context for the registered cluster. The
  `battlefield-production-kubeconfig` credential must match that profile's live
  cluster UID.

Each build needs enough free space and inodes in its workspace for parallel Go
compilation; see [disk quota](#disk-quota-and-go-caches) when that runs out.

### Concurrency

One build at a time runs the parallel PR checks. The `PR continuous integration`
stage holds the `battlefield-pr-verification` lock, because several of its checks
use every CPU: a second build starting them starves the first past its test, browser
and deployment-script time limits. Other PR builds queue for the lock in arrival
order, each occupying an executor while it waits. The stage's 30-minute limit starts
when the build gets the lock, so time in the queue does not count against it. The
image build and image scan stages that follow run outside the lock, with 15 minutes
each, and can overlap the next build's checks. Each build
[records the host's load](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/ci.md#pull-request-verification) during the
locked stage.

`main` builds and deliveries do not take that lock, so each can overlap one PR
build; builds isolate PostgreSQL test ports, the browser tests' network and image
tags, so they do not collide on those. The delivery job runs one build at a time and
holds the `battlefield-production-platform` lock throughout, the same lock the other
platform jobs take for their whole operation. It reads the pin once it has the lock,
and its time limit starts then too. Size executors to the host's capacity; sharing the agent does not remove locking
requirements for other deployment or drill jobs.

### Shared CI and production agent

Every Jenkinsfile runs on this one agent. That is a deliberate tradeoff for a small
project with trusted build authors. PR scripts and dependency installers run with
access to the shared host and its Docker daemon, which is effectively privileged
host access, so mistakes or malicious code can affect production. Jenkins gives the
[production credentials](#credentials) only to the platform jobs, which run from
trusted `main`. That is not a security boundary on this host: every build runs as the
agent user, who can read the registered production kubeconfig and any file that a
running job has bound.

Only accounts that can push to the repository can start a PR build, because the
[repository job](#repository-job) never discovers fork PRs. Keep builds off the
controller's built-in node. Revisit isolation before accepting contributors without
push access: a separate CI VM and Docker daemon,
delivery credentials scoped to trusted jobs, and controller-enforced node access.
A second label or executor on this host would not provide that isolation.

## Credentials

On a fresh install, CI bootstrap creates these credentials from
`ci-credentials.json`.
[Clean installation inputs](ci-bootstrap.md#clean-installation-inputs) is the
authoritative input schema. Every job can bind the global ones:

| ID | Kind | Used for |
| --- | --- | --- |
| `github-app-battlefield` | GitHub App | Repository scans and checkouts, and the `Coverage` check |
| `battlefield-ghcr` | username/password | GitHub Packages login with only `read:packages` and `write:packages` |
| `battlefield-cosign-key` | secret file | Encrypted Cosign private key |
| `battlefield-cosign-password` | secret text | Password for the encrypted signing key |
| `battlefield-cosign-public-key` | secret file | Reviewed public verification keys: one, or two during a [key rotation](supply-chain-runbook.md#signing-key-rotation) |

The production credentials are in the `battlefield-platform` folder. Only its jobs can
bind them, so a pull-request build cannot, even with an edited Jenkinsfile. The folder
also holds the [host inputs](platform-jobs.md#managed-credentials).

| ID | Kind | Used for |
| --- | --- | --- |
| `battlefield-production-kubeconfig` | secret file | Dedicated production kubeconfig; bound only during delivery, the load test and monitoring operations |
| `battlefield-production-access-service-token` | secret file | Restricted CI service identity; bound only for production smoke, load and authenticated response capture |
| `battlefield-production-application-env` | secret file | Production application `.env`; bound only during delivery and CLI worker repairs |

The assurance job's `provider-eval` mode also uses `battlefield-openai-api-key` or
`battlefield-gemini-api-key` (secret text), which you add by hand. Never expose
signing or provider credentials to pull-request stages.

### Production application configuration

The `battlefield-production-application-env` credential holds the production
application `.env`: database, authentication, provider and integration settings.
The delivery job and the [CLI worker job](cli-worker.md) bind it as
`BATTLEFIELD_APPLICATION_FILE`; pull-request stages never do. The file is parsed as
literal data, and Jenkins binds no separate database credential.

Keep no `.env`, and no backup copy of one, in the agent user's home: every build,
pull requests included, runs as that user and can read its files. The agent's
`~/.config/autonomous-battlefield/production/deployment.env` identifies the cluster
and stays there. Keep the master copy of `.env` outside the agent host. To change a
setting, edit that copy, upload it over the credential's file on the
`battlefield-platform` folder's **Credentials** page, then start
`battlefield-platform/delivery`.

The settings must match the pinned release. A delivery stops before it changes the
cluster when the file lacks a setting that the release needs, or has one that the release
does not know. Check this also before you pin an earlier release.

The credential removes the standing copy from the agent user's home; it does not
isolate the file. While a delivery or CLI worker job has it bound, a build running
on another of the agent's executors can read the temporary copy; see
[shared CI and production agent](#shared-ci-and-production-agent).

### CI service identity

Provision the `battlefield-production-access-service-token` file and the
production `BATTLEFIELD_ACCESS_CI_CLIENT_ID` before delivery. The
[CI service identity](access.md#ci-service-identity) procedure
covers the JSON schema, the Cloudflare Service Auth policy, expiry monitoring and
rotation. Jenkins validates the credential's local metadata before rollout, then
tests read-only service access through the public hostname; it needs no copied
browser session cookie.

## GitHub integration

### GitHub App and the Coverage check

GitHub lets only GitHub Apps, not personal access tokens, create Check Runs. The
PR pipeline uses Jenkins `publishChecks` to add a `Coverage` check showing the Go
statement percentage and the four frontend percentages. It fails when Go
statement coverage or any frontend metric is below 80%; **Details** opens the
Jenkins console.

Jenkins also reports each build of the repository job as the `Jenkins` check. The
platform jobs, delivery included, report nothing to GitHub: they read `main`, so
their result would replace that of the `main` build on its commit.

To create the app for a new installation:

1. In GitHub, open **Settings > Developer settings > GitHub Apps > New GitHub
   App** and give it a unique name, such as `Jenkins OrdinalFrontier`.
2. Grant these repository permissions: Checks and Commit statuses **Read and
   write**; Contents, Metadata and Pull requests **Read-only**.
3. Disable the app webhook, because GitHub cannot reach Jenkins.
4. Install the app only on `twhAuto/autonomous_battlefield`, then generate and
   download a private key.
5. Convert the key to the PKCS#8 form Jenkins expects:

   ```bash
   openssl pkcs8 -topk8 -inform PEM -outform PEM \
     -in downloaded-github-app-key.pem \
     -out jenkins-github-app-key.pem -nocrypt
   ```

6. Supply the app ID and converted key as `github-app-battlefield` in
   `ci-credentials.json`. On an existing controller, update that credential in
   **Manage Jenkins > Credentials**, then run **Scan Repository Now**.

### Branch protection

`dev` intentionally has no ruleset, so maintainers can push to it directly; Jenkins
still runs on PRs into `dev`, but its results there are advisory. In
**Settings > Rules > Rulesets**, the `main` ruleset should:

1. require a pull request before merging and block direct pushes;
2. require the Jenkins PR result named `Jenkins`;
3. require the separate `Coverage` check;
4. require the branch to be up to date before merging, when that fits the merge
   strategy.

Do not require the `main` build result as a pre-merge check: that build exists
only after GitHub creates the merge commit.

The ruleset for `release`, the [release pin](#release-pin) branch, should require
a pull request and block force pushes and deletion. It must not require checks:
the branch has no `Jenkinsfile`, so Jenkins builds no PR into it.

Ruleset enforcement depends on the repository's visibility and GitHub plan; if either
changes, confirm GitHub still reports the rulesets as active rather than treating the
checks as advisory.

## Production delivery

A merge into the game's `main` [builds and signs a release](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/ci.md#main-build)
but deploys nothing. Merging a changed
[release pin](#release-pin) deploys the release that the pin names.

`battlefield-platform/delivery` runs:

1. The [checks of the pinned release](#release-pin), then a checkout of the application
   at its revision. The [game's files](../../README.md#the-games-files) come from that
   revision; every script and other manifest comes from `main` of this repository. The
   build's description names both revisions.
2. An update of the [public tunnel](access.md#production-profile-and-tunnel-activation), if it
   is running. Its connectors restart only when their configuration, credentials or image
   changed. If this fails, the application stays untouched.
3. Production rollout of every component except monitoring with the dedicated
   kubeconfig, recorded previous backend and frontend digests, migration gating, and
   Kyverno admission verification.
4. Application smoke verification, then parallel k6 smoke load and a ZAP baseline
   check.
5. An atomic update of the private, cluster-bound recovery image record, after all
   rollout and runtime checks pass.
6. A read-only CLI worker check (`cli-worker.py verify`). A down or out-of-sync
   worker marks the build unstable, never failed, and never triggers rollback;
   repair it with [`battlefield-platform/cli`](cli-worker.md). A worker older than
   the release, or Codex other than the pinned release, is only a notice.
7. A read-only [monitoring check](observability.md#change-production-monitoring). Broken
   monitoring also only marks the build unstable; repair it with
   `battlefield-platform/observability`.

Every rollout applies the production `.env` and restarts the application pods, even
when no image changed. To apply a settings change, start the delivery job by hand; it
deploys the pinned release again. The settings reach the cluster before the backup and the
migration, which creates new database logins. If either fails, a pod that restarts cannot
sign in with a new login: repair the cause and deliver again.

[Deployment components](deployment.md#deployment-components) lists what each rollout
stage applies, and the
[supply-chain assets](../../delivery/supply-chain/README.md) describe the trust
root. The delivery job calls the shared `delivery/scripts/deploy.sh`, `smoke-test.sh` and
`rollback.sh` entry points. The registered profile's `BF_DRIVER` selects the
cluster driver; the production profile selects K3s, and a profile without it
defaults to Kind. Application rollouts have a five-minute budget.

Before the migration Job, the deploy streams a `pg_dump` from the Postgres pod
through `age` into `~/.local/state/battlefield/backups` on the agent, encrypted to
the `BF_BACKUP_RECIPIENT` public key in the production `deployment.env`, while
`pg_restore --list` checks the same stream inside the pod. Only ciphertext reaches
the disk. The dump and its check get five minutes each (`BACKUP_TIMEOUT`, default
`300s`). The limit applies inside the Postgres pod, and `kubectl exec` gets 15
seconds more. `pg_dump` gives up on table locks after one minute. If a step fails or
runs out of time, encryption fails, the profile has no valid recipient, or the agent
lacks `age`, the deploy deletes the partial dump and stops before the migration Job,
so production keeps its running release. A failed dump or check also prints the
`battlefield-postgres-0` pod status, its recent events, and the database sessions
with their states, wait events, transaction ages and blocking sessions. Use that
output to find a restarting pod or a session holding locks before starting the
delivery again. After a verified backup, the deploy keeps the newest three encrypted dumps
(`pre-migration-*.dump.age`) and deletes older ones and any plaintext
`pre-migration-*.dump`, because each holds a full copy of the database, member
emails included.

A migration that fails is tried again until the same five-minute budget ends. Then, or when
somebody stops the delivery, the deploy removes the Job, so that it cannot start again later.
PostgreSQL undoes its open transaction. If the migration was waiting for a lock, its session
may stay until it gets that lock, but commits nothing. If the log says that the Job could not be
removed, it can still change the database:
[remove it](incident-runbooks.md#end-a-blocking-session) before anything else.

The CI role installs `age`. Generate the key pair on the operator workstation and
keep the private key there, with the other
[operator recovery inputs](server-rebuild-contract.md#state-and-credential-locations);
it never goes on the host. `age-keygen` prints the public key:

```bash
age-keygen -o ~/.config/autonomous-battlefield/server/backup-identity.txt
```

Add the public key to the production `deployment.env` as
`BF_BACKUP_RECIPIENT=age1…`, or pass it as `BACKUP_RECIPIENT` to
`delivery/scripts/setup-environment.sh` when registering a cluster. To inspect a dump,
decrypt it on the workstation and stream the plaintext, substituting the
[registered operator and host](server-rebuild-contract.md#registered-facts):

```bash
ssh -o IdentitiesOnly=yes -i ~/.ssh/battlefield-automation <operator>@<host> \
  'cat ~/.local/state/battlefield/backups/<dump>.dump.age' |
  age --decrypt --identity ~/.config/autonomous-battlefield/server/backup-identity.txt |
  pg_restore --list
```

To restore, stream the same decrypted output into `pg_restore --no-owner
--exit-on-error --single-transaction` for the target database, whose roles must
already exist, as in the [cluster move](k3s-delivery.md#move-production-to-a-new-cluster).

### Release pin

The `release` branch of this repository holds one file, also called `release`, with the
full reference of one signed
[release file](supply-chain-runbook.md#artifact-identity-and-retention). GitHub cannot
reach Jenkins, so `battlefield-platform/delivery` looks for a changed pin itself and
deploys the release it names. It refuses a release, before production changes, when:

- its signature does not verify, or its content does not match the pin;
- its revision is not in the history of the application's `main`;
- the production database has a newer migration than the release knows.

To deploy another release, take its reference from `artifacts/release/reference.txt` of
its `main` build, open the pull request with your own GitHub login, and merge it:

```bash
export BATTLEFIELD_APPLICATION_DIR=/path/to/autonomous_battlefield
./delivery/scripts/pin-release.sh <repository>:<revision>@sha256:<digest>
```

The pull request changes only the pin and lists the application's merges between the two
releases. It also says whether their task protocols differ. The AI gateway refuses a CLI worker
whose protocol is not the one of the delivered release, until you
[update the worker](cli-worker.md#worker-upgrades). After an automatic rollback the worker may
still have the protocol of the release before the failed one. The reference of an earlier build
goes back to that release. A merge into `main` of this repository starts no delivery: a changed
script or manifest reaches production with the next one.

A delivery that fails is not repeated until the pin changes or you start the job by
hand. Until one delivery has reached production, start every one by hand: the job refuses to
start by itself, because production on a new server may not be restored yet.

### Rollback

Before deploying, `delivery/scripts/capture-rollback-images.sh` records the deployed
backend and frontend digests. If an application apply or rollout fails,
`delivery/scripts/deploy.sh` can reapply a temporary overlay with the previous images.
If an application-related deployment later fails smoke testing,
`delivery/scripts/rollback-on-failed-verification.sh` calls `delivery/scripts/rollback.sh` to
restore those two exact digests, but only when the recovery record approves that
image pair. An absent or mismatched record requires operator recovery. Both paths first
print each API pod's recent [`auth_failure` reasons](access.md#diagnose-an-origin-401)
to the build log, because the rollback replaces those pods and their logs.

After an automatic rollback, the pin still names the failed release. Pin the previous
release again, so that the next delivery does not repeat the failed one.

Automatic rollback does not rerun migrations, and it is skipped when
`DEPLOY_COMPONENTS` selects no application component. Database
migrations are never reversed automatically, so each migration must stay
compatible with the previous application revision.

### Production k6 and ZAP

Every delivery runs a short k6 load with `delivery/scripts/load-test.sh`. For a longer one, start
`battlefield-platform/load` and set its virtual users and duration. It waits for a running
delivery or platform job to finish, and they wait for it.

The load test reads the authentication mode and the enrolled CI client ID from the
deployed `battlefield-auth` Secret. It validates the service-token JSON and mounts
it read-only, so secret values never appear as Docker arguments. The scenario comes from the
game and refuses redirects; the container sees no other folder of the game.

`delivery/scripts/security-scan.sh` scans passively. It captures authenticated GET responses for
`/v1/auth/session`, `/v1/scenarios` and `/livez`, verifies the CI identity and the
catalog response, and strips credential and cookie headers before exporting a HAR.
`delivery/lib/application-files.sh` names the scenario and the reads that belong to the game.
The scanner receives no credentials, runs with `--network none` and imports the
recorded responses without resending them. It fails on high-risk findings and
writes `artifacts/security/zap/coverage.json` to record this limited coverage. It
does not certify authenticated admin or player routes or the whole frontend;
broader crawling and role-specific security tests belong in staging. See
[ZAP HAR import](https://www.zaproxy.org/docs/desktop/addons/import-export/automation/).

Kubelet scrapes in production need trusted kubelet certificates; see
[production kubelet TLS](observability.md#production-kubelet-tls).

## Troubleshooting

| Symptom | Meaning and check |
| --- | --- |
| A new PR or commit has no build | The periodic scan hasn't run yet. Run **Scan Repository Now** on `autonomous-battlefield`. |
| A feature-branch push has no stages | Intentional. Open a PR into `dev` to trigger CI. |
| A new PR shows only build `#1` | Build numbering is local to each `PR-N` job; this is not evidence that history was deleted. |
| A merged pin deploys nothing | Open **Git Polling Log** on `battlefield-platform/delivery`. If the job waits for the `battlefield-production-platform` lock, finish or stop the platform job that holds it. |
| `battlefield-local` is offline | Run `systemctl --user status jenkins-agent`, confirm the controller is active, and restart the user service after fixing the reported error. |
| Frontend exits with `default.conf.template: Permission denied` | Private agent checkouts use mode `0600`, so the Dockerfile must set readable config modes and a traversable template directory; keep `UMask=0077` on the agent. Run the game's [`test-frontend-image.sh`](https://github.com/twhAuto/autonomous_battlefield/blob/main/scripts/test/test-frontend-image.sh) before publishing the fix. |
| Frontend proxy returns `502` | Confirm `API_UPSTREAM` renders as `battlefield-api.battlefield.svc.cluster.local:8080`, then check the frontend logs and the `battlefield-api` Service endpoints. |
| `kind load docker-image` says the image is not present and is loading | Informational: kind is copying a host image into the cluster node. |

### Disk quota and Go caches

Pipelines keep `GOCACHE`, `GOTMPDIR` and temporary files in the build's temporary
workspace and delete it after every build. If a build still reports
`disk quota exceeded`, inspect capacity, inodes, the user quota and leftover
caches from older or interrupted builds:

```bash
df -h /tmp "$HOME/jenkins-agent"
df -i /tmp "$HOME/jenkins-agent"
quota -s 2>/dev/null || true
du -sh /tmp/autonomous-battlefield-go-cache-* /tmp/go-build* 2>/dev/null || true
find /tmp -maxdepth 1 -user "$(id -un)" -type d \
  \( -name 'autonomous-battlefield-go-cache-*' -o -name 'go-build*' \) -print
```

After all builds have stopped, remove only the directories that the last command
printed. They are compiler caches and interrupted Go work trees, not build
evidence:

```bash
find /tmp -maxdepth 1 -user "$(id -un)" -type d \
  \( -name 'autonomous-battlefield-go-cache-*' -o -name 'go-build*' \) \
  -exec rm -rf -- {} +
```

If standard-library packages appear missing, check the Go installation as the
agent account. `go list sync/atomic` must print `sync/atomic`; a stale cache from
a replaced Go installation can otherwise hide packages.

```bash
go version
go list sync/atomic
```

### Trivy database download

The source-security launcher prepares the vulnerability database in the persistent
Docker volume `autonomous-battlefield-trivy-cache` (override with
`TRIVY_CACHE_VOLUME`). It tries `mirror.gcr.io/aquasec/trivy-db:2`, then
`ghcr.io/aquasecurity/trivy-db:2`, with a three-minute timeout each. Only after a
successful preparation does the scan use `--skip-db-update`; cached data alone
does not bypass a failed preparation, and two failures fail the security gate.
Kubernetes policy checks still run and publish their reports.

A `read: connection reset by peer` during preparation is a download failure, not a
vulnerability finding. If both registries fail, check the agent's and containers'
connectivity to them and rerun.

### k6 HTTPS trust

`delivery/scripts/load-test.sh` mounts the agent's `/etc/ssl/certs/ca-certificates.crt` read-only
and points `SSL_CERT_FILE` at it, so k6 trusts the agent's installed private CAs
while keeping TLS verification. `K6_CA_BUNDLE` selects another readable, nonempty
PEM bundle; a missing or empty bundle fails before k6 starts. Browser trust
settings do not affect k6. Public Cloudflare endpoints use public roots, so add a
private CA only when a target needs one.

### Daily startup after a reboot

Jenkins runs on the server, and production Kubernetes runs in its
Terraform-managed K3s VM. Old Kind data is retained for migration recovery, with
its application writers and tunnel connectors stopped. After a reboot, verify those
services, run `DEPLOY_ENV=production ./delivery/scripts/smoke-test.sh` as the agent
account, and start `battlefield-platform/observability` with `verify`. Do not run the dev
bootstrap on this machine. If the production cluster is missing, recover its data and
registered identity rather than recreating it.

[Production setup](deployment.md#production-setup) covers production registration and
configuration, and [K3s delivery](k3s-delivery.md) covers the kubeconfig credential
and database export and restore. WSL needs only Docker and its dev cluster for
local work; a local Jenkins need not be running.
