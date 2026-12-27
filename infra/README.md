# Infrastructure

These folders describe the servers, the cluster and everything that runs on them. The
commands that use them are in [`scripts/`](../scripts/), and the runbooks in
[`docs/operations/`](../docs/operations/).

| Directory | Ownership and entry point |
| --- | --- |
| [`deploy/`](deploy/) | Kubernetes bases/overlays, image admission, CLI worker assets and [deployment policies](deploy/policy/README.md); [deployment guide](../docs/operations/deployment.md) |
| [`ansible/`](ansible/) | Host and service configuration; [server bootstrap](../docs/operations/server-bootstrap.md) |
| [`libvirt/`](libvirt/) | Persistent VM, network and disks; [K3s VM](../docs/operations/k3s-vm.md) |
| [`k3s/`](k3s/) | Cluster configuration and platform pins; [K3s platform](../docs/operations/k3s-platform.md) |
| [`jenkins/`](jenkins/) | Pipelines, job definitions and plugin pins; [platform jobs](../docs/operations/platform-jobs.md) |
| [`aws/`](aws/README.md) | Separate Terraform reference for AWS |

The game's own Kubernetes files and settings are in
[autonomous_battlefield](https://github.com/twhAuto/autonomous_battlefield/tree/main/infra/deploy/base),
which also holds the [local environment](https://github.com/twhAuto/autonomous_battlefield/blob/main/docs/developer/local-setup.md).
