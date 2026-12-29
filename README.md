# ordinalfrontier-infra

This repository runs OrdinalFrontier: the server, its virtual machines and K3s cluster,
delivery, Jenkins, monitoring and backups. The game itself is in
[autonomous_battlefield](https://github.com/twhAuto/autonomous_battlefield).

## What is here

| Folder | Holds |
| --- | --- |
| [`infra/`](infra/README.md) | Kubernetes files, Ansible, Terraform, K3s settings and Jenkins jobs |
| [`scripts/`](scripts/) | The commands that use them: `infra/` for servers, `cd/` for delivery, `ops/` for operations, `ci/` for Jenkins and checks |
| [`docs/operations/`](docs/operations/) | Runbooks. Start with [deployment](docs/operations/deployment.md), [Jenkins](docs/operations/jenkins.md) and [platform jobs](docs/operations/platform-jobs.md) |
| [`docs/developer/`](docs/developer/) | [What each script does and how it is tested](docs/developer/tooling-guide.md), and the shared guides for agents |

Production is changed only by the Jenkins jobs that read `main` of this repository, and by an
operator who follows a runbook. The history up to the split was copied from
`autonomous_battlefield`, and its commit messages link to the pull requests there.

## The game's files

The game says what runs and what it needs. This repository says where and how it runs. The
game's Kubernetes files, settings list with its rules, supported CLI versions and load
scenario stay with the game, and the scripts here read them from a checkout of it. Except for
those rules and the scenario, they run no code of the game. `BATTLEFIELD_APPLICATION_DIR`
names the checkout. It needs a version that has the folder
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
python3 scripts/test/test-doc-links.py      # links between the docs here
python3 scripts/test/test-jenkins-jobs.py
```

[`Jenkinsfile`](Jenkinsfile) runs the same checks for a
[pull request into `main`](docs/operations/jenkins.md#pull-requests-of-this-repository).

## Contributing

Agents follow [AGENTS.md](AGENTS.md). The rules, skills and review tools that all
OrdinalFrontier repositories share come from
[wh-dev-tools](https://github.com/twhAuto/wh-dev-tools). The project does not accept outside
contributions.

## Licence

See [LICENSE](LICENSE). The source is published for portfolio and learning purposes.
