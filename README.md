# ordinalfrontier-infra

This repository runs OrdinalFrontier: the server, its virtual machines and K3s cluster,
delivery, Jenkins, monitoring and backups. The game itself is in
[autonomous_battlefield](https://github.com/twhAuto/autonomous_battlefield).

## What is here

Each layer has its own folder, with its files next to the commands that use them:

| Folder | Holds | Start with |
| --- | --- | --- |
| [`foundation/`](foundation/) | The server, its virtual machines, the K3s cluster, the host for AI command-line tools and public access: Ansible, Terraform and settings | [Server bootstrap](docs/operations/server-bootstrap.md) |
| [`services/`](services/) | The services that applications there use: Jenkins and its jobs, PostgreSQL, the gateway, monitoring, logs and Langfuse | [Platform jobs](docs/operations/platform-jobs.md) |
| [`delivery/`](delivery/) | How a release is checked, deployed, taken back and tested, and the rules an image must meet | [Deployment](docs/operations/deployment.md) |
| [`environments/`](environments/) | What differs between production and a local cluster | [Overlays](docs/operations/deployment.md#overlays) |
| [`scripts/`](scripts/) | The checks of this repository | [Tooling guide](docs/developer/tooling-guide.md) |
| [`docs/`](docs/) | Runbooks in `operations/`, and in `developer/` what each script does and how it is tested | |

A separate Terraform reference for AWS is in [`foundation/aws/`](foundation/aws/README.md).
To run something besides the game here, follow
[add another application](docs/operations/add-application.md).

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
python3 scripts/test/test-doc-links.py      # links between the docs here
python3 scripts/test/test-jenkins-jobs.py
```

[`Jenkinsfile`](Jenkinsfile) runs the same checks for a
[pull request into `dev` or `main`](docs/operations/jenkins.md#pull-requests-of-this-repository).

## Contributing

Agents follow [AGENTS.md](AGENTS.md). The rules that all OrdinalFrontier repositories share
come from [wh-dev-tools](https://github.com/twhAuto/wh-dev-tools). The shared skills, including
cross-review, come from [wh-agent-skills](https://github.com/twhAuto/wh-agent-skills), a
submodule in `.agents/shared-skills`. A normal clone does not fetch it, and the checks do not
need it. Run these once in a clone, so that it and its new worktrees have the skills:

```bash
git submodule update --init .agents/shared-skills
python3 .agents/shared-skills/skills.py setup
```

The project does not accept outside contributions.

## Licence

See [LICENSE](LICENSE). The source is published for portfolio and learning purposes.
