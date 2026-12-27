# Compare production with this repository

Production is changed by the `battlefield-platform` jobs, which read `autonomous_battlefield`.
The jobs in the Jenkins folder `ordinalfrontier-operations` read this repository instead. They
show whether its files describe production as it runs, and they cannot change it.

| Job | Compares |
| --- | --- |
| `host` | The server's own setup |
| `vm` | The virtual machine of the cluster |
| `k3s` | K3s and what is installed in it for every application |
| `cli` | The CLI worker, its settings and its release |
| `observability` | Monitoring |

Start a job with **Build with Parameters**:

- `verify` checks that this part of production works.
- `plan` lists what the files here would change. The build is green when that is nothing, and
  unstable when production differs.

Each job reads `main` of this repository and, for the
[game's files](../../README.md#the-games-files), `main` of `autonomous_battlefield`. It holds
the same lock as delivery and the `battlefield-platform` jobs, so they wait for each other. The
reports are attached to the build. Like the jobs that change production, a check writes the
operator's private working files on the server, such as Terraform's variables.

## Who can use the credentials

[`Jenkinsfile.check`](../../infra/jenkins/Jenkinsfile.check) has no step that changes
production, but its credentials could. Whoever can change `main` can change that file, so
`main` needs its branch rule for as long as the folder holds credentials.

Pull requests are checked by the separate job `ordinalfrontier-infra`, because a pull request
can edit the [`Jenkinsfile`](../../Jenkinsfile) it runs. That job is outside the folder and
cannot bind the folder's credentials. It builds only branches of this repository, never forks.
The builds still share one server with production; see
[shared CI and production agent](jenkins.md#shared-ci-and-production-agent).

## Create or update the jobs

You need an API token of a Jenkins administrator in a private file, and the Jenkins GitHub App
needs access to this repository. Open a tunnel to Jenkins in one terminal:

```bash
ssh -N -L 8080:127.0.0.1:8080 <operator>@<host>
```

Then create the folder and the jobs. Run the same command again after a change to a job's
definition. It starts no build, keeps the folder's credentials, and stops if somebody else made
an item with the same name.

```bash
python3 scripts/infra/seed-checks.py --token-file /absolute/private/path
```

Add these secret files to the folder's credentials, with the same values as in
`battlefield-platform`:

| ID | Used by |
| --- | --- |
| `host-inventory`, `host-vault-password`, `host-sudo-password` | `host`, `vm`, `k3s` |
| `host-inputs` | `host` |
| `battlefield-production-application-env` | `cli` |
| `battlefield-production-kubeconfig` | `observability` |

The jobs also use the global credential `battlefield-ghcr` to read images.
