# Supply-chain and recovery runbook

## Artifact identity and retention

The deployed unit is a full `repository@sha256:...` reference. Jenkins archives
reports, SBOM copies, provenance summaries, AI manifests, deployment digests, and
test evidence; it does not archive image tarballs. GHCR is the source of truth.
Release subjects are permanent, while non-release main subjects remain for at least
90 days or the last 20 successful builds, whichever is greater.

The [delivery job](jenkins.md#release-pin) deploys only from a signed
[release file](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/releases.md#release-file), which names the images of one
release and its newest database migration. Always verify it by digest: a tag can move, and
the signature covers only the digest.

Retention automation must begin in report-only mode. Before deletion it must
subtract every digest referenced by a live environment, the recorded rollback pair,
a release, an active incident, or a legal hold. Package deletion is not enabled by
this repository.
Cosign v3 OCI referrers and the Kyverno-compatible legacy `.sig` and `.att`
digest tags are evidence belonging to their subject; retention must preserve or
remove them as one unit and must never orphan a deployable subject from either
verification layout.

### Run a retention inventory

Run `delivery/scripts/ghcr-retention-report.sh` with a
registered deployment environment and `GH_TOKEN` carrying `read:packages` access.
The shared environment resolver verifies the selected cluster. The script writes
package-version inventories and the protected digests (running, rollback, and the
[K3s registry test](k3s-platform.md#verification-and-private-outputs)) under
the checkout's `artifacts/retention/` (`REPORT_DIR` overrides the destination;
relative overrides resolve from the caller's directory; `GHCR_OWNER` overrides
the package owner). The rollback file also resolves from the checkout. A failed
cluster or registry read stops collection before publishing any report files,
preserving the previous inventory and its timestamp. A successful cluster read
with no digest-pinned running images also fails before publication, even if rollback
digests exist; tag-only or empty deployments cannot establish a protected set.
The report is staged in a sibling directory and swapped into place by two renames,
so the destination never holds a mix of old and new files, though it is briefly
absent between them. Files from earlier runs that the script no longer writes are
removed. A lock beside the destination refuses a concurrent run. If the swap fails,
the previous report is restored. If restoring also fails, or the run is
interrupted mid-swap, the previous report stays beside the destination as
`.retention-retired.*`, and the script names it when it can. It does not delete
registry versions. Treat missing
cluster or rollback evidence as incomplete inventory before making any deletion
decision; the report is advisory, not an automated retention policy.

## Image pins

CI tool images and the images in this repository's Kubernetes manifests are pinned by
digest, as `name:tag@sha256:<digest>`. A moved upstream tag, or an image retagged in the
shared Jenkins agent's Docker cache by another build, therefore cannot change what they run.
The tool images include Cosign and Crane, which receive registry credentials. Images that the
Langfuse Helm chart selects (`services/langfuse/values.yaml`) are referenced by tag and
are not covered. The kind cluster applies Kyverno's release manifest only when its SHA-256
matches `KYVERNO_INSTALL_SHA256` in `scripts/ci/tool-versions.env`.

`scripts/test/test-repository-rules.py` fails on an unpinned image. Nothing updates the
digests automatically. Refresh them when moving to a new tag, and at least monthly:

1. Run `scripts/dev/check-image-pins.py` on a machine with Docker Buildx and registry
   access. It resolves each recorded tag's multi-platform index digest and prints `CURRENT`
   or `STALE` for every pin without editing files. It exits 1 if any pin is stale and 2 if a
   tag cannot be resolved.
2. Replace the digest, and the tag if moving to a new one; `docker buildx
   imagetools inspect name:tag` prints a new tag's digest. When changing
   `KYVERNO_VERSION`, set `KYVERNO_INSTALL_SHA256` to the `sha256sum` of that
   release's `install.yaml`.
3. Raise the change as a pull request, which runs the checks.

The game pins [the images it builds from and its own tools](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/ci.md#image-pins).

## Signing-key rotation

The credential `battlefield-cosign-public-key` can hold several public keys in one file, so that
releases of the present and the next key both stay deployable during the change. The delivery
check accepts an image when its signature and all its attestations come from the same one of
these keys. The admission policy checks each of them on its own, and also accepts a mix of the
trusted keys. A `main` build of the game reads only the first key in the file, which must belong
to its signing key.

1. Open a reviewed security ticket. Record the SHA-256 checksum of the present public key file.
2. On an administrator's machine, run `cosign generate-key-pair` with a new password. Keep
   `cosign.key` and the password out of Git and agent workspaces.
3. Put both public keys into one file, the new one first: `cat cosign.pub present.pub >both.pub`.
4. While no `main` build and no delivery runs, replace three
   [credentials](jenkins.md#credentials) together: `battlefield-cosign-public-key` with
   `both.pub`, `battlefield-cosign-key` with the new `cosign.key`, and
   `battlefield-cosign-password` with its password.
5. Run a `main` build of the game. The newest release does not fit the first key, so the build
   makes both images again and signs them and the new release file with the new key.
6. [Deliver that release](jenkins.md#release-pin). The delivery gives both keys to the admission
   policy before it replaces a Pod, so the keys do not prevent a [rollback](jenkins.md#rollback).
   A release with a new database migration still does.
7. Replace the same three values in the sealed
   [installation inputs](ci-bootstrap.md#clean-installation-inputs), from which a new Jenkins
   gets its credentials.
8. When no release of the earlier key may be needed for a rollback, remove that key from the
   credential and from the installation inputs. The next delivery removes it from the policy.
9. Record the checksums, dates, evidence and credential owners in the ticket.

For suspected compromise, do not keep the old key beside the new one. Stop promotion, revoke
Jenkins access, remove the key from the credential and the admission policy, inventory every
subject it signed, and restore only digests independently verified and re-signed by the
incident key. Never delete evidence during the investigation.

## Refused images

An image is checked twice. `verify-registry-images.sh` checks it before a delivery changes
anything, and the Kyverno policy checks it again when the cluster creates a Pod:

| Image | Delivery check | Admission policy |
| --- | --- | --- |
| Unsigned, or signed with another key | Refused | Refused |
| An attestation is missing, changed, or belongs to another image | Refused | Refused |
| Named by a tag | Refused | Checked like a digest, and the Pod gets the digest that the tag had at that moment |
| Signed with one trusted key and attested with another, during a key rotation | Refused | Accepted |
| Signed for another commit than the release names | Refused | Not compared: the policy does not know the expected commit |

The two checks read different copies of the attestations, which
[deployment](deployment.md#verified-registry-delivery) describes. If only one copy is missing or
changed, the check that reads the other copy can still accept the image.

The webhook allows 30 seconds per request to fetch registry signatures and attestations
(`webhookConfiguration.timeoutSeconds`). Verification stays enforced with
`failurePolicy: Fail`; the timeout never waives missing or invalid evidence.

Two tests prove the refusals, each with its reason, on images signed with throw-away keys:

- `scripts/test/test-image-rejection.py` runs the delivery check. It is part of
  `test-infra.sh`, so Jenkins runs it for
  [pull requests](jenkins.md#pull-requests-of-this-repository) and keeps its report with the
  build.
- `scripts/test/rehearse-image-admission.py` runs the policy on its own disposable kind
  cluster, with the Kyverno version for kind and the one for K3s. It takes several minutes and
  no job runs it. Run it after a change to the policy, to either Kyverno version or to how
  images are signed.

Both write their report to `artifacts/image-rejection/`.

## Rollback and cluster recreation

Jenkins records the previous backend/frontend digest pair before rollout.
Application rollout or smoke-test failure can restore that verified pair with
`delivery/scripts/rollback.sh`; database migrations are not reversed. See
[Jenkins production delivery](jenkins.md#production-delivery).

A lost registered cluster requires explicit recovery. The
[server rebuild contract](server-rebuild-contract.md#ownership-locking-and-recovery-objectives)
defines what can be recovered. There is no separate lost-cluster restore runbook:
register the replacement cluster and restore a verified database dump using the
registration and dump/restore steps in
[K3s delivery](k3s-delivery.md#move-production-to-a-new-cluster).
Then authenticate to GHCR and deploy the verified stored digest pair. Restoring
images does not restore PostgreSQL data; normal bootstrap refuses to recreate a
missing registered cluster.

## Disaster-recovery exercises

Nothing runs on a schedule, because production is often switched off. Run these
exercises on demand, before relying on a recovery path and after changing
delivery, migration or credential handling.

- In a disposable environment, restore a database backup into a replacement
  cluster, register its verified identity, and restore the last known-good digest
  pair.
- Exercise MCP capability-secret rotation and authentication credential
  rotation for the configured mode. Production uses the
  [Access service-token rotation procedure](access.md#expiry-and-rotation);
  password/session-signing secrets belong only to local-password development.
- Exercise engine lease reclaim, duplicate submission, PostgreSQL restart, AI
  gateway outage, provider timeout/429, failed migration, failed rollout, and
  rollback.
- Before an AWS production deployment: restore RDS from backup, disrupt an EKS
  pod and node, and complete Terraform teardown in a disposable account. This
  applies to the [AWS reference](deployment.md#moving-the-deployment-to-aws), not
  the current Kind/K3s delivery gate.

Archive the command transcript, timestamps, digest pair, recovery point/recovery
time, smoke/load results, failures, and follow-up tickets. The included Kind failure
script automates only the safe disposable-cluster subset; failed-migration and RDS
restore drills remain explicitly reviewed manual operations.
