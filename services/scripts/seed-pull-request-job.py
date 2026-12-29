#!/usr/bin/env python3
"""Create or update the Jenkins job that checks pull requests of this repository; never start a build."""
import argparse
import getpass
import importlib.util
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('seed_platform', ROOT / 'services/scripts/seed-platform.py')
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)

PULL_REQUESTS = 'ordinalfrontier-infra'
# It stands outside the platform folder: a pull request can edit its Jenkinsfile, so it must not
# reach the folder's credentials. It finds only pull requests from branches of the repository, never from forks.
PULL_REQUEST_JOB = f'''
<org.jenkinsci.plugins.workflow.multibranch.WorkflowMultiBranchProject>
  <description>{seed.MARKER}: pull request checks of ordinalfrontier-infra</description>
  <orphanedItemStrategy class="com.cloudbees.hudson.plugins.folder.computed.DefaultOrphanedItemStrategy">
    <pruneDeadBranches>true</pruneDeadBranches>
    <daysToKeep>30</daysToKeep>
    <numToKeep>20</numToKeep>
  </orphanedItemStrategy>
  <triggers>
    <com.cloudbees.hudson.plugins.folder.computed.PeriodicFolderTrigger>
      <spec>* * * * *</spec>
      <interval>120000</interval>
    </com.cloudbees.hudson.plugins.folder.computed.PeriodicFolderTrigger>
  </triggers>
  <disabled>false</disabled>
  <sources class="jenkins.branch.MultiBranchProject$BranchSourceList">
    <data>
      <jenkins.branch.BranchSource>
        <source class="org.jenkinsci.plugins.github_branch_source.GitHubSCMSource">
          <id>1</id>
          <credentialsId>github-app-battlefield</credentialsId>
          <repoOwner>twhAuto</repoOwner>
          <repository>ordinalfrontier-infra</repository>
          <repositoryUrl>{seed.REPOSITORY}</repositoryUrl>
          <traits>
            <org.jenkinsci.plugins.github__branch__source.OriginPullRequestDiscoveryTrait>
              <strategyId>1</strategyId>
            </org.jenkinsci.plugins.github__branch__source.OriginPullRequestDiscoveryTrait>
          </traits>
        </source>
      </jenkins.branch.BranchSource>
    </data>
  </sources>
  <factory class="org.jenkinsci.plugins.workflow.multibranch.WorkflowBranchProjectFactory">
    <scriptPath>Jenkinsfile</scriptPath>
  </factory>
</org.jenkinsci.plugins.workflow.multibranch.WorkflowMultiBranchProject>
'''.strip().encode()


def seed_job(client):
    seed.check_plugins(client)
    seed.validate_pipeline(client, 'Jenkinsfile')
    seed.ensure_item(client, 'job/' + PULL_REQUESTS, 'createItem?name=' + PULL_REQUESTS, PULL_REQUEST_JOB)
    print(f'Configured {PULL_REQUESTS}. No build was started.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8080', help='HTTPS, or an SSH tunnel to Jenkins')
    parser.add_argument('--user', default='whtan')
    parser.add_argument('--token-file', type=seed.bootstrap.safe_path, help='private file; without it the token is asked for')
    args = parser.parse_args()
    token = seed.bootstrap.private_file(args.token_file).read_text() if args.token_file else getpass.getpass('Jenkins API token: ')
    seed_job(seed.Jenkins(args.url, args.user, token.strip()))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, ET.ParseError) as error:
        print('Jenkins job: ' + (str(error) if isinstance(error, ValueError) else 'Setup failed; no private response published'), file=sys.stderr)
        sys.exit(1)
