# ordinalfrontier-infra

This repository runs OrdinalFrontier: the server, its virtual machines and K3s cluster,
delivery, Jenkins, monitoring and backups. The game itself is in
[autonomous_battlefield](https://github.com/twhAuto/autonomous_battlefield).

> **Production is managed from the copy of these files in `autonomous_battlefield`.**
> Nothing in this repository deploys. Make a change to production there.

## What is here

| Folder | Holds |
| --- | --- |
| [`infra/`](infra/README.md) | Kubernetes files, Ansible, Terraform, K3s settings and Jenkins jobs |
| [`scripts/`](scripts/) | The commands that use them: `infra/` for servers, `cd/` for delivery, `ops/` for operations, `ci/` for Jenkins and checks |
| [`docs/operations/`](docs/operations/) | Runbooks. Start with [deployment](docs/operations/deployment.md), [Jenkins](docs/operations/jenkins.md) and [platform jobs](docs/operations/platform-jobs.md) |

The runbooks are written for a checkout of `autonomous_battlefield`, so some commands use
scripts that exist only there. The history up to the split was copied from that repository,
and its commit messages link to the pull requests there.

## The game's files

The game says what runs and what it needs. This repository says where and how it runs. The
game's Kubernetes files, settings list, supported CLI versions, load test and security scan
stay with the game, and the scripts here read them from a checkout of it.
`BATTLEFIELD_APPLICATION_DIR` names that checkout. It needs a version that has the folder
`infra/deploy/base/application-settings`; older ones cannot be deployed from here.

## Checks

The checks need Docker, `kubectl`, Node.js, Python 3.12 and Terraform. The first run installs
a pinned Ansible in your cache folder.

```bash
export BATTLEFIELD_APPLICATION_DIR=/path/to/autonomous_battlefield
./scripts/test/test-infra.sh     # servers, cluster and delivery, with stand-ins for real systems
./scripts/ci/check-policy.sh     # secrets, risky settings, Kubernetes schemas and policy
python3 scripts/dev/shared-files.py check   # copies from wh-dev-tools
python3 scripts/test/test-cross-review.py
python3 scripts/test/test-jenkins-jobs.py
```

[`Jenkinsfile`](Jenkinsfile) runs the same checks for a pull request into `main`. Other
Jenkins jobs [compare production with this repository](docs/operations/production-checks.md).

## Contributing

Agents follow [AGENTS.md](AGENTS.md). The rules, skills and review tools that all
OrdinalFrontier repositories share come from
[wh-dev-tools](https://github.com/twhAuto/wh-dev-tools). The project does not accept outside
contributions.

## Licence

See [LICENSE](LICENSE). The source is published for portfolio and learning purposes.
