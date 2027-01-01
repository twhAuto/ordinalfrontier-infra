# Incident runbooks

Use this guide when an alert fires or players report a problem. Each section says what to
look at, what to do and how to see that it worked. Every alert of the game links to its
section with `runbook_url`. Nothing sends alerts to you:
[Prometheus](#before-you-change-anything) lists them.

| What you see | Section |
| --- | --- |
| `BattlefieldMetricsTargetDown` | [A metrics target is down](#a-metrics-target-is-down) |
| `BattlefieldAPIAvailabilityBudgetBurnFast` or `…Slow`, errors on the site | [The API returns errors](#the-api-returns-errors) |
| `BattlefieldEngineNotClaiming`, `BattlefieldEngineProcessingFailure`, battles that stay queued or stand still | [Battles stall or fail](#battles-stall-or-fail) |
| Cancelled statements, slow pages, a full disk | [The database is saturated](#the-database-is-saturated) |
| Decisions or faction backgrounds that wait for a worker | [Model work waits](#model-work-waits) |
| Factions that keep playing the fallback plan | [A model provider fails](#a-model-provider-fails) |

The last three have no alert of their own. They show first as one of the alerts above, or
in the game.

## Before you change anything

Work on the host in this repository, signed in as the registered operator, and select the
cluster for `kubectl` and for `delivery/scripts/ai-policy.sh`:

```bash
export DEPLOY_ENV=production BATTLEFIELD_POSTGRES_POD=battlefield-postgres-0
export KUBECONFIG="$HOME/.config/autonomous-battlefield/$DEPLOY_ENV/kubeconfig"
kubectl get pods --namespace battlefield --output wide
```

On a local cluster use `dev` in place of `production`. Run the SQL of this guide through this
function. It cannot change a row, and it stops a slow query:

```bash
readonly_sql() {
  kubectl exec --stdin --namespace battlefield battlefield-postgres-0 -- sh -c \
    'PGOPTIONS="-c default_transaction_read_only=on -c statement_timeout=10s" \
      psql --no-psqlrc --username "$POSTGRES_USER" --dbname "$POSTGRES_DB"'
}
readonly_sql <<<'SELECT now();'
```

For the PromQL, forward Prometheus of the same cluster in a second shell with the same exports.
Then `http://localhost:9090` has `/alerts`, `/targets` and the query page:

```bash
kubectl port-forward --namespace battlefield service/battlefield-prometheus 9090:9090
```

A restart deletes the pod's own log, and replacing the Prometheus or Tempo pod deletes its
metrics or traces. [Save the evidence](#save-evidence-and-escalate) before you restart
anything. If a delivery ran shortly before the problem, read its build log first. A failed
one [restores the previous images](jenkins.md#rollback) only when the recovery record allows
it, and the log says whether it did.

## A metrics target is down

Prometheus could not read `/metrics` of an API, engine or other pod. The alert names the
component and the pod.

1. Look at the pod, its last exit and its events:

   ```bash
   kubectl describe pod --namespace battlefield <pod>
   kubectl logs --namespace battlefield <pod> --previous --tail 50
   ```

2. Act on what you find:

   | Finding | Do |
   | --- | --- |
   | The pod is gone, and its replacement is ready | Nothing. The alert ends with the old target |
   | `OOMKilled` or repeated restarts | Save the previous log. For PostgreSQL continue at [the database](#the-database-is-saturated); otherwise correct the limit or the cause in a release |
   | `configuration_load_failed` or `database_connect_retry` in the log | The settings or the database are the cause, not the pod. Continue at [the API](#the-api-returns-errors) |
   | `ImagePullBackOff`, or a Kyverno message in the events | Follow the [supply-chain runbook](supply-chain-runbook.md) |
   | The pod is ready and only the scrape fails | Read the target's error on the `/targets` page of Prometheus. A timeout points at a network policy: read the pod's with `kubectl describe networkpolicy --namespace battlefield`. A delivery sets them, not the monitoring job |

3. It worked when `up{job="battlefield-pods"}` is 1 for every pod.

## The API returns errors

The share of 5xx answers uses up the error budget. Errors before the API, such as a
Cloudflare 502, do not count here; see [tunnel operations](access.md#tunnel-operations).

1. Find the failing route, then its errors:

   ```promql
   sum by (route, code) (increase(battlefield_http_server_requests_total{component="api",code=~"5.."}[1h]))
   ```

   ```text
   service: api and level: ERROR
   ```

   The first is for Prometheus, the second for Kibana.

2. Act on what you find:

   | Finding | Do |
   | --- | --- |
   | API pods are not ready, and their log has `access_keys_load_failed` | They never loaded the sign-in keys. Look up the code in [diagnose an origin 401](access.md#diagnose-an-origin-401) |
   | API pods are not ready for another reason | The API is ready only while PostgreSQL answers. Continue at [the database](#the-database-is-saturated) |
   | The errors name a cancelled statement | Continue at [the database](#the-database-is-saturated) |
   | Errors on sign-in only | [Diagnose an origin 401](access.md#diagnose-an-origin-401) |
   | One route fails since a delivery | [Pin the previous release](jenkins.md#release-pin). Delivery refuses it if the database has a newer migration: then correct the fault in a new release, or see [database-aware rollback](k3s-delivery.md#database-aware-rollback) |

3. It worked when the failing route answers again and has no new errors. Use the route, then run
   the query with `[5m]` in place of `[1h]`: only codes below 500 may grow.

   ```promql
   sum by (route, code) (increase(battlefield_http_server_requests_total{component="api"}[5m]))
   ```

   The slow alert looks at six hours, so it can stay on for a while after the cause is gone.

## Battles stall or fail

1. Ask whether the engine can work. `worker_ready` must be 1. When active battles equal the
   slots, the engine is full and more battles wait:

   ```promql
   battlefield_engine_worker_ready{component="engine"}
   sum(battlefield_engine_active_battles{component="engine"}) / sum(battlefield_engine_battle_slots{component="engine"})
   ```

2. List the unfinished battles, and how battles failed today:

   ```sql
   SELECT id, status, paused, attempt - graceful_requeues AS used_attempts, current_tick, requested_ticks,
          date_trunc('second', now() - created_at) AS age, date_trunc('second', lease_expires_at - now()) AS lease_left
   FROM battle_runs WHERE status IN ('queued', 'running') ORDER BY created_at;

   SELECT error_code, count(*), max(completed_at) AS latest FROM battle_runs
   WHERE status = 'failed' AND completed_at > now() - interval '1 day' GROUP BY 1;
   ```

3. Act on what you find. The game describes
   [retries, slots and recovery](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/architecture/system-architecture.md#battle-retries).

   | Finding | Do |
   | --- | --- |
   | Engine not ready, `battle_claim_failed` in its log | The log names the database error. Continue at [the database](#the-database-is-saturated) |
   | Queued battles and no free slot | Wait, or ask the owners of paused battles: a paused running battle keeps its slot |
   | Running, `lease_left` above zero, the tick stands still for minutes | The battle waits for its models. Continue at [model work](#model-work-waits) |
   | Running, `lease_left` below zero | Its engine is gone. A free slot claims it again and starts it from tick 0. If none does, restart the engine |
   | `attempts_exhausted` | Battles crashed the engine or lost their lease again and again. Save the log of the engine's previous container, then look for restarts |
   | `invalid_scenario` | The stored scenario does not fit the engine. Going back one release can help; the battle itself cannot be repaired |
   | `battle_timeout` | The battle was unfinished an hour after its creation. Look for the cause in the rows above |
   | `battle_lease_lost` in the log, and the battle is running again | Another claim took it over. Look for a slow database or a paused host at that time |

   Restarting the engine is safe. It hands its battles back first, which uses none of their
   attempts, and they start again from tick 0:

   ```bash
   kubectl rollout restart --namespace battlefield deployment/battlefield-engine
   kubectl rollout status --namespace battlefield deployment/battlefield-engine
   ```

   To end one battle, stop it in the game as its owner or as an Admin. Do not change
   `battle_runs` by hand: a running engine would not notice.

4. It worked when the tick of a running battle grows, and a new scripted battle completes.

## The database is saturated

PostgreSQL is one pod, so everything waits for it. The services cancel a statement that runs
too long, which shows as `SQLSTATE 57014` in the logs and as `battle_requeued_after_limit`.

1. Look at the processor, the disk and the sessions. The processor query shows cores; compare
   it with the limit in
   [`postgres-statefulset.yaml`](../../services/infrastructure/postgres-statefulset.yaml):

   ```promql
   sum(rate(container_cpu_usage_seconds_total{namespace="battlefield", pod="battlefield-postgres-0", container="postgres"}[5m]))
   ```

   ```bash
   kubectl exec --namespace battlefield battlefield-postgres-0 -- df -h /var/lib/postgresql/data
   ```

   ```sql
   SELECT usename, state, wait_event_type, count(*), date_trunc('second', max(now() - state_change)) AS longest
   FROM pg_stat_activity WHERE datname = current_database() GROUP BY 1, 2, 3 ORDER BY 4 DESC;

   SELECT blocked.pid, left(blocked.query, 60) AS waiting, blocker.pid AS blocker, blocker.usename AS held_by,
          blocker.state, date_trunc('second', now() - blocker.xact_start) AS open_for
   FROM pg_stat_activity blocked
   CROSS JOIN LATERAL unnest(pg_blocking_pids(blocked.pid)) AS holder(pid)
   JOIN pg_stat_activity blocker ON blocker.pid = holder.pid;
   ```

2. Act on what you find:

   | Finding | Do |
   | --- | --- |
   | One session blocks others, and it is an operator's | Ask who runs it, or [end it](#end-a-blocking-session) |
   | One session blocks others, and it is a migration's | [Remove the migration](#end-a-blocking-session) before its session |
   | A load test runs | Stop its Jenkins build |
   | The processor is at its limit without a load test | Fewer battles help, more API pods do not. Raise the limit in the manifest and deliver |
   | `FATAL: sorry, too many clients` | Compare the sessions per login with the pool sizes of the game's [settings](https://github.com/twhAuto/autonomous_battlefield/blob/main/backend/config.yaml), times the pods |
   | The disk is nearly full | Nothing deletes battles. Free space on the filesystem that [K3s, images and the volumes share](k3s-delivery.md#deliver-and-verify), or extend it. Never delete files in the data folder |
   | The pod does not start, or its log names damaged data | Stop here, keep the volume, and continue at [escalate](#save-evidence-and-escalate) |

   Restarting PostgreSQL drops every connection and uses an attempt of each running battle. It
   rarely helps, so leave it for last.

3. It worked when no session waits for a lock, `battlefield_engine_worker_ready` is 1 and
   `/readyz` of every API pod answers 200, which makes the pods ready.

### End a blocking session

This interrupts somebody's work and undoes its open transaction. `readonly_sql` does not prevent
it. Run the blocking query again right before, and take the number in the column **`blocker`**,
not `pid`, which is a session that waits:

```sql
SELECT pg_terminate_backend(<blocker>);
```

A migration connects again as long as its Job exists. Stop the delivery build if one runs, and
wait for its end. Then remove the Job and make sure that its pods are gone, because a delivery
that cannot reach the cluster leaves them behind:

```bash
kubectl delete job --namespace battlefield battlefield-migrate --ignore-not-found
kubectl wait --for=delete pod --namespace battlefield --timeout=2m \
  --selector app.kubernetes.io/component=migration
```

Only if both succeed, run the blocking query again and end the session if it is still there.

## Model work waits

Every model decision and faction background is a task in PostgreSQL. A worker must claim it:
the `battlefield-agent` pod runs the `api` tasks, and the worker in the
[CLI virtual machine](cli-worker.md) the `cli` ones. Tasks have a deadline and then fail by
themselves, so a backlog needs no cleaning.

1. See what waits and who still claims:

   ```sql
   SELECT type, runtime, profile_id, status, count(*), date_trunc('second', max(now() - created_at)) AS oldest,
          date_trunc('second', min(expires_at - now())) AS next_deadline
   FROM agent_tasks WHERE status IN ('queued', 'running') GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4;

   SELECT runtime, worker_id, count(*) AS claimed, max(claimed_at) AS latest
   FROM agent_tasks WHERE claimed_at > now() - interval '1 hour' GROUP BY 1, 2;
   ```

   The [stop switch](access.md#limits-and-the-stop-switch) shows whether AI is on, and how many
   CLI slots exist and are in use: `delivery/scripts/ai-policy.sh status`.

2. Act on what you find:

   | Finding | Do |
   | --- | --- |
   | `cli` tasks wait and no `cli` worker claims | Run `verify` of [`battlefield-platform/cli`](cli-worker.md#verify-plan-and-apply). It names the broken part, and `apply` repairs it |
   | `agent claim status 409` in the worker's journal | The worker is older than the release. `apply` of the same job updates it |
   | `agent claim status 401` in the worker's journal | The gateway refuses the worker's secret. `apply` of the same job sets it again |
   | `api` tasks wait and no `api` worker claims | `kubectl rollout restart --namespace battlefield deployment/battlefield-agent` |
   | Nobody claims anything | Look at the `battlefield-ai-gateway` pod and for `agent_task_claim_failed` in its log |
   | All slots are busy and tasks still succeed | Wait. More slots need [more worker capacity](cli-worker-verification.md#concurrent-decisions) too |

   A restarted agent first reports the work it was doing. Battles use their fallback plan for
   those decisions.

3. It worked when `oldest` falls and a new decision is claimed within seconds.

## A model provider fails

Battles go on without the provider: a faction without an answer plays a
[fallback plan](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/architecture/system-architecture.md#53-timeout-and-fallback).
A provider that answers with an error costs little time. One that does not answer holds each
decision window until its deadline.

1. Compare the profiles over the last hour:

   ```sql
   SELECT profile_id, status, error_category, count(*), max(finished_at) AS latest
   FROM agent_tasks WHERE finished_at > now() - interval '1 hour' GROUP BY 1, 2, 3 ORDER BY 1, 4 DESC;
   ```

   The `agent_task_failed` log has the provider's own message. For an `api` task it is in
   Kibana, for a `cli` task in the
   [worker's journal](cli-worker-verification.md#troubleshooting-and-recovery). The game lists
   every [error category](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/architecture/ai-decisions.md#submission-failures-and-fallback-attribution).

2. Act on what you find:

   | Finding | Do |
   | --- | --- |
   | `rate_limit` or `provider_rate_limited` | The allowance is used up. Wait, or offer another profile |
   | `cli` on every run of one profile, and the log names the sign-in | [Sign in again](cli-worker-verification.md#provider-login) |
   | `provider` or `timeout` on one profile only | Check the provider's status page. Switch the profile off for everyone under [model access](access.md#model-access-and-role-preview). Only new battles and requests notice |
   | The same on every profile | Look for the cause here first: the network of the agent and of the virtual machine, and [model work](#model-work-waits) |
   | Running battles must not wait any longer, or costs run away | `delivery/scripts/ai-policy.sh stop`. Every model decision then falls back at once |

3. When the cause is gone, undo what you switched off: give the profile its roles back, or run
   `delivery/scripts/ai-policy.sh start`. Then ask for one faction background with that profile.
   It worked when its task ends as `succeeded`.

## Save evidence and escalate

Save the state before a restart. These commands only read:

```bash
incident="$HOME/.local/state/battlefield/incidents/$(date -u +%Y%m%dT%H%M%SZ)"
install -d -m 700 "$incident"
kubectl get pods --namespace battlefield --output wide > "$incident/pods.txt"
kubectl get events --namespace battlefield --sort-by .lastTimestamp > "$incident/events.txt"
for app in api engine ai-gateway agent; do
  kubectl logs --namespace battlefield "deployment/battlefield-$app" --all-pods --since 24h --timestamps > "$incident/$app.log"
done
kubectl logs --namespace battlefield <restarted-pod> --previous > "$incident/previous.log"
```

Add the output of the queries you ran, and screenshots of the dashboards: metrics and traces
live only as long as their pods. Kibana keeps the logs for the
[retention period](observability.md#storage-and-access-by-environment).

Then open a ticket with:

- when it started and ended in UTC, and who noticed it;
- the alert or symptom, and what players could not do;
- the revision of the running release and the last delivery;
- what you found, every command that changed something, and its result;
- the folder with the evidence. It stays on the host: logs can contain player IDs, and this
  repository and its pull requests are public.

One person runs production, so there is nobody to hand over to. Escalate by making the
situation safe and stopping there, when:

- data could be damaged or lost. [Stop everything that writes](#stop-everything-that-writes), and
  keep the volume. A [backup taken before a migration](jenkins.md#production-delivery) can be
  restored, but everything after it is lost;

- somebody got access they should not have. Follow
  [exposure requirements](access.md#exposure-requirements) and
  [tunnel operations](access.md#tunnel-operations) to close the public way in, and run
  `delivery/scripts/ai-policy.sh stop`;
- a signing key or credential leaked. Follow the [supply-chain runbook](supply-chain-runbook.md)
  or [expiry and rotation](access.md#expiry-and-rotation);
- the cluster or the host is lost. Follow the
  [server rebuild contract](server-rebuild-contract.md).

### Stop everything that writes

1. In Jenkins, disable `battlefield-platform/delivery`. If it is running, stop the build and wait
   for its end: it can migrate the database, and its recovery can start the services again.
2. Stop a migration, whose open transaction is undone, and the services:

   ```bash
   kubectl delete job --namespace battlefield battlefield-migrate --ignore-not-found
   kubectl scale --namespace battlefield --replicas 0 \
     deployment/battlefield-api deployment/battlefield-engine deployment/battlefield-ai-gateway
   ```

3. Wait until their pods are gone. A pod that is still ending can connect and write again, so do
   not go on if this fails:

   ```bash
   kubectl wait --for=delete pod --namespace battlefield --timeout=2m \
     --selector 'app.kubernetes.io/component in (api, engine, ai-gateway, migration)'
   ```

4. Check that no other session is left. This must return no row:

   ```sql
   SELECT pid, usename, state FROM pg_stat_activity
   WHERE datname = current_database() AND pid <> pg_backend_pid();
   ```

To start again, enable the job and run it: a delivery sets the number of pods.
