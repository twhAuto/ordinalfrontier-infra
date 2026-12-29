# Deployment policy

[`kubernetes/workload.rego`](kubernetes/workload.rego) contains the Conftest checks
for rendered Kubernetes workloads. The
[policy check](../../../scripts/ci/check-policy.sh) runs them during CI, and the game runs its own
copy on its workloads;
[supply-chain assets](../supply-chain/README.md) own image-admission configuration.

An exception is valid only when a reviewed Notion ticket records its owner, exact
resource/rule, justification, compensating control, expiry date and removal plan.
Link that ticket beside the narrow exception. Permanent, repository-wide or
undocumented bypasses are rejected.
