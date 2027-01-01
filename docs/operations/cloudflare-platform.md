# Cloudflare capture and reviewed lifecycle

The Cloudflare Ansible workflow manages the existing locally managed tunnel,
proxied application CNAME and self-hosted Access application/policies. It preserves
the current account, zone, audience, issuer, connector secret and service identities
when adopting. Application delivery continues to consume its existing production
profile; merging this code never provisions Cloudflare resources.

The API operations use Cloudflare's documented [local tunnel creation](https://developers.cloudflare.com/api/resources/zero_trust/subresources/tunnels/subresources/cloudflared/methods/create/),
[application policies](https://developers.cloudflare.com/api/resources/zero_trust/subresources/access/subresources/applications/subresources/policies/methods/list/)
and [reusable policies](https://developers.cloudflare.com/api/resources/zero_trust/subresources/access/subresources/policies/) contracts.
Creation copies the captured policy definitions into new reusable policies, then
creates the Access application with those policy links. It verifies Access before
creating the tunnel and publishing DNS. The workflow never starts a connector.

## Prerequisites and ownership

Use the Linux/WSL operator controller that holds the registered
`~/.config/autonomous-battlefield/server/inventory.json` and strict SSH access to
the Ubuntu host. Python, OpenSSH and the pinned Ansible tools installed by
`./foundation/scripts/server.sh tools` are required. `--local` is available when the
controller is that registered Ubuntu host. Cloudflare operations need no sudo.

Keep the scoped API token at
`~/.config/autonomous-battlefield/bootstrap/cloudflare-api-token`, mode `0600`.
Use Account Cloudflare Tunnel Edit, Access Apps and Policies Edit,
Access Organizations/Identity Providers/Groups Read (Edit also works), Access
Service Tokens Read (Edit also works), and Zone DNS Edit/Zone Read restricted to
the intended account and zone. An API token cannot recover an existing connector
secret or an issued Access service-token secret. Capture requires the retained
production profile, connector JSON and application `.env` in the registered host's
production directory. A host that keeps its `.env` as a
[Jenkins credential](jenkins.md#production-application-configuration) needs a
private copy placed there for the capture and removed afterwards.

Account creation, domain/registrar ownership, external identity-provider setup and
interactive sign-in remain manual prerequisites. Existing referenced identity
providers, groups and service tokens must still exist for fresh creation. Their
IDs and service client identities are preserved; the workflow neither creates nor
rotates them. Player-group membership remains owned by the application, is checked
for unsafe broad selectors and is included in stale-plan observations, but is
never overwritten from a capture. Group membership may be empty, denying entry.

The supported contract is deliberately narrow: one exact hostname, local tunnel,
proxied CNAME, explicit email/group human rules and explicit service-token rules.
Bypass policies, wildcard/additional application domains, nested/broad groups,
unknown security fields and conflicting resources stop the operation. Existing
App Launcher and unrelated resources are outside ownership. A TXT/CAA or other
additional DNS record at the application hostname is also refused; this contract
owns one CNAME exclusively. Configuration drift is refused; this is not a general
Access policy editor or credential rotator. An intentional policy or service-token change
is made by hand and then [recorded](#record-an-intentional-policy-change).

## Capture and adopt the current production configuration

Capture is read-only at Cloudflare and on the host. It compares the deployed
hostname, issuer, audience and tunnel with the live API, then encrypts the versioned
configuration, policy definitions and connector credentials. No token or policy
membership is printed. Use a new Vault path for each capture; old inputs remain.

```bash
private_dir="$HOME/.config/autonomous-battlefield/server"
python3 foundation/scripts/cloudflare.py capture \
  --zone ordinalfrontier.com \
  --vault "$private_dir/cloudflare-inputs.vault"
```

For saved password automation, add `--vault-password-file` pointing to a private
non-executable file outside Git. Otherwise Ansible prompts through the terminal.
Never paste tokens, passwords or decrypted Vault contents into a command or chat.

After promotion, use a clean checkout of the exact fetched `origin/main`. Plan,
apply and verify reject feature/PR revisions and dirty checkouts. They validate the
registered host identity, serialize controller state, and hold the existing host
operation lock used by platform/deployment operations. Schedule these operations
when no Jenkins delivery or platform job runs: lock contention fails immediately, so a
delivery that reaches a held host lock must be started again after its release.
The playbook receives only a private input-file path. API strings and credentials
are parsed as JSON inside the module and never enter Ansible templating.

```bash
git fetch origin
revision="$(git rev-parse origin/main)"
# Run from a clean checkout whose HEAD equals this revision.
python3 foundation/scripts/cloudflare.py plan --revision "$revision" \
  --vault "$private_dir/cloudflare-inputs.vault" \
  --report "$private_dir/cloudflare-plan.json"
```

Review the report's hostname, revision, mode, identity/observation fingerprints and
`changes`. First adoption should show only `record_ownership`: it makes no
Cloudflare API writes and leaves the existing production profile untouched. A
plan expires after 30 minutes. Changed inputs, host identity, observed policies,
referenced group membership or cloud identities invalidate the approval.

```bash
python3 foundation/scripts/cloudflare.py apply --revision "$revision" \
  --vault "$private_dir/cloudflare-inputs.vault" \
  --review "$private_dir/cloudflare-plan.json" \
  --report "$private_dir/cloudflare-applied.json"
python3 foundation/scripts/cloudflare.py verify --revision "$revision" \
  --vault "$private_dir/cloudflare-inputs.vault" \
  --report "$private_dir/cloudflare-verified.json"
python3 foundation/scripts/cloudflare.py plan --revision "$revision" \
  --vault "$private_dir/cloudflare-inputs.vault" \
  --report "$private_dir/cloudflare-repeat-plan.json"
```

Verification and the repeat plan must report no changes. Each report path must be
new. Apply consumes its review before mutation; a failed operation needs a fresh
plan. Reports contain no memberships, connector secret or service client identity.
Verify live adoption separately from disposable lifecycle testing.

## Record an intentional policy change

Apply records a digest of the captured inputs, so after a policy or service-token change
made by hand, plan, apply and verify refuse both the old capture and a new one. To record
the change, give the new capture and the recorded one:

1. Capture the configuration again into a new Vault path, as above. Keep the earlier Vault:
   the workflow accepts only the inputs it recorded.
2. Plan with both:

   ```bash
   python3 foundation/scripts/cloudflare.py plan --revision "$revision" \
     --previous-vault "$private_dir/cloudflare-inputs.vault" \
     --vault "$private_dir/cloudflare-inputs-2.vault" \
     --report "$private_dir/cloudflare-update-plan.json"
   ```

3. Compare `ownership_update` in the report with the change you made. For every policy that
   was added, removed or changed it shows the earlier and the new fingerprint, decision,
   precedence, number of selectors of each kind and the settings that are present.
   `changed_fields` names every setting that differs: stop when it lists one that you did not
   mean to change, such as `mfa_config` or `session_duration`. For the groups, service tokens
   and identity providers that the policies name, the report shows the fingerprints that came
   and went. Names, addresses, client IDs and the values of other settings stay out of the
   report: read those of an added policy in the Cloudflare dashboard. `changes` must be
   `update_ownership` alone.
4. Run apply with the same two Vaults and `--review`. Then run verify and a repeat plan with
   the new Vault only; both must report no changes.
5. Use the new Vault in place of `cloudflare-inputs.vault` in every other command of this
   guide. The earlier one still holds the access that the change removed.

The plan stops when the live configuration differs from the new capture, when the previous
Vault is not the recorded one, or when anything except policies and the identities they name
differs between the two: account, zone, hostname, issuer, tunnel, DNS record, application or
connector credential. Only an adopted application can be updated this way, not one that this
workflow created. Apply changes nothing at Cloudflare and replaces `owner.json` in one step,
so an interrupted run leaves either the earlier record or the new one. Plan again with the
same two Vaults to find out which:

- `changes` lists `update_ownership`: the earlier record is in place. Continue at step 3.
- `changes` is empty and `ownership_update` is absent: the update is recorded. Apply this plan
  with the new Vault only, which writes the exported files again, then verify as in step 4.

## Fresh creation and delivery handoff

Reuse the captured policy intent and existing external identity references. The source must
be the capture that apply recorded last: an earlier one can bring back access that was
removed since, and nothing in `prepare-create` checks this. Choose
an unused exact hostname in the same zone and a unique name. To rebuild deleted
resources at the original hostname, that hostname and the corresponding names must
actually be absent; this command never replaces retained resources.

```bash
python3 foundation/scripts/cloudflare.py prepare-create \
  --source-vault "$private_dir/cloudflare-inputs.vault" \
  --hostname fresh.ordinalfrontier.com --name ordinalfrontier-fresh \
  --vault "$private_dir/cloudflare-fresh.vault"
```

Run and review plan/apply/verify with the new Vault using the commands above and
fresh report paths. Creation allocates new resource IDs, an Access audience and a
new connector secret; it does not reuse the old tunnel identity. Policies are
created first, the app is linked and verified, and DNS is published last. A matching
name without a recorded ID is not sufficient ownership, including after timeouts.

Canonical operator state is under
`~/.local/state/battlefield/cloudflare/<identity-fingerprint>/` on the controller:

- `owner.json`: private retained resource IDs, input binding and connector secret.
- `review.json`: one expiring approval bound to source, inputs, host and observation.
- `tunnel-credentials.json`: connector credentials in the existing delivery format.
- `handoff.json`: application issuer/audience/public-origin and deployment tunnel
  settings, with the credential file path. These are inputs to the existing
  production-profile setup, not an automatic traffic cutover.

All files are private to the operator and must stay outside Git, artifacts and
shared backups. Keep this controller state with its encrypted capture for recovery;
changing controllers does not move it automatically. For fresh delivery, consume
the handoff values through the existing [production setup](deployment.md#production-setup) and
[production access](access.md) procedures, retaining the other application
secrets, roles and pinned cloudflared image. The existing renderer enforces Access
at the connector, validates the API audience and uses a final 404 catch-all. The
new workflow does not modify Kubernetes, `.env`, Jenkins credentials or live routing.

## Failure and recovery boundaries

Successful API mutations are journaled by ID. A definite non-timeout client rejection (400/401/403/404/405/409/422/429)
retains confirmed prior steps; rerun and review a new plan to resume. No completed
step or secret is recreated. Connection loss, malformed successful responses and
other ambiguous POST results retain `pending` and block further mutation. Inspect
the private journal and Cloudflare audit/resource state before an operator-directed
recovery; do not delete state or retry a name match to force progress. Never delete
production resources merely to satisfy a fresh-create plan.

There is no automatic destructive rollback, policy overwrite, DNS retargeting,
account migration or credential rotation. Keep the saved Vault, API token and
controller state private. Scheduled/off-host backup policy remains deferred.

## Verification

`python3 scripts/test/test-cloudflare.py` exercises synthetic API lifecycle,
pagination, failed/ambiguous requests, unsafe selectors, ownership drift, review
expiry/replay, ownership updates, private-file rules and secret-free reporting. It runs in the full
[infrastructure suite](../../README.md#checks) with Ansible syntax checks.

The optional live fixture uses a random `battlefield-ab141-test-*` hostname and
resource names in the captured zone. It creates a protected application and idle
tunnel, verifies repeat apply and explicit adoption, then deletes only its recorded
IDs after rechecking configuration. It never runs a connector, invokes a model,
changes current memberships or cuts over production traffic. It compares the
original resources before/after and retains private cleanup evidence. Ambiguous
results or unexpected drift stop cleanup for investigation. Give it the capture that apply
recorded last, because it compares the original resources with that capture.

```bash
python3 foundation/scripts/rehearse-cloudflare.py \
  --vault "$private_dir/cloudflare-inputs.vault" \
  --evidence-dir "$HOME/.local/state/autonomous-battlefield/evidence/cloudflare-new"
```
