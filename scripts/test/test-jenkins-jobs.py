#!/usr/bin/env python3
"""The Jenkins jobs that read this repository: where they run, and what they read before credentials."""
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
APPLICATION = Path(os.environ.get('BATTLEFIELD_APPLICATION_DIR') or ROOT)
spec = importlib.util.spec_from_file_location('seed_pull_request_job', ROOT / 'services/scripts/seed-pull-request-job.py')
pull_requests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pull_requests)
seed = pull_requests.seed
JOB = 'job/ordinalfrontier-infra'
REPOSITORY = 'https://github.com/twhAuto/ordinalfrontier-infra.git'


class Client:
    """Jenkins, holding the definition of each item by its path."""
    def __init__(self, items=()):
        self.items, self.writes = dict(items), []

    def request(self, path, data=None, missing=False, content_type=None):
        if data is None:
            return self.items.get(path.removesuffix('/config.xml'))
        self.writes.append(path)
        parent, create, name = path.partition('createItem?name=')
        self.items[parent + 'job/' + name if create else path.removesuffix('/config.xml')] = data


def run_seed(client):
    with patch.object(seed, 'check_plugins') as plugins, patch.object(seed, 'validate_pipeline') as validate, \
            redirect_stdout(io.StringIO()):
        pull_requests.seed_job(client)
    plugins.assert_called_once_with(client)
    validate.assert_called_once_with(client, 'Jenkinsfile')


class SeedTests(unittest.TestCase):
    def test_creates_one_job_outside_every_folder_and_then_only_updates_it(self):
        client = Client()
        run_seed(client)
        run_seed(client)
        self.assertEqual(client.writes, ['createItem?name=ordinalfrontier-infra', JOB + '/config.xml'])

    def test_a_job_of_somebody_else_is_left_alone(self):
        foreign = ET.fromstring(pull_requests.PULL_REQUEST_JOB)
        foreign.find('description').text = 'by hand'
        client = Client({JOB: ET.tostring(foreign)})
        with self.assertRaisesRegex(ValueError, 'unowned'):
            run_seed(client)
        self.assertEqual(client.writes, [])

    def test_it_never_builds_forks(self):
        job = ET.fromstring(pull_requests.PULL_REQUEST_JOB)
        source = job.find('.//source')
        self.assertEqual((source.findtext('repoOwner'), source.findtext('repository'), source.findtext('repositoryUrl')),
                         ('twhAuto', 'ordinalfrontier-infra', REPOSITORY))
        self.assertEqual([trait.tag.rsplit('.', 1)[-1] for trait in source.find('traits')], ['OriginPullRequestDiscoveryTrait'])


class PipelineTests(unittest.TestCase):
    def test_pull_requests_into_dev_and_main_run_every_stage(self):
        # A stage that leaves one out is skipped, and the build still passes.
        text = (ROOT / 'Jenkinsfile').read_text()
        conditions = re.findall(r'when \{(.*?)\n {12}\}', text, re.DOTALL)
        self.assertEqual(len(conditions), text.count('when {'))
        for condition in conditions:
            self.assertEqual(re.findall(r"changeRequest target: '(\w+)'", condition), ['dev', 'main'])
            self.assertIn('anyOf {', condition)

    def test_every_pipeline_with_production_access_runs_only_in_its_platform_job(self):
        pipelines = {path.name: path.read_text() for path in (ROOT / 'services/jenkins').glob('Jenkinsfile.*')}
        self.assertEqual(set(pipelines), {Path(path).name for path in seed.COMPONENTS.values()})
        for name, text in pipelines.items():
            self.assertRegex(text, r"if \(env\.JOB_NAME != 'battlefield-platform/[a-z0-9]+' \|\| env\.CHANGE_ID\)", name)

    def test_no_job_runs_a_file_of_the_application(self):
        for path in (ROOT / 'services/jenkins').glob('Jenkinsfile.*'):
            self.assertNotRegex(path.read_text(), r'BATTLEFIELD_APPLICATION_DIR\}?/', path.name)

    def test_jobs_that_need_the_application_check_it_out_before_they_read_credentials(self):
        for name, state in {'cli': 'pinned', 'load': 'pinned', 'observability': 'pinned', 'delivery': 'main'}.items():
            text = (ROOT / 'services/jenkins' / ('Jenkinsfile.' + name)).read_text()
            order = [text.index(part) for part in (
                'env.CHANGE_ID', 'deleteDir()', 'env.BATTLEFIELD_APPLICATION_DIR = ',
                './delivery/scripts/checkout-application.sh ' + state)]
            with self.subTest(pipeline=name):
                self.assertEqual(order, sorted(order))
                self.assertEqual(text.count('checkout-application.sh'), 1)
                stages = text[text.index('stages {'):]
                self.assertNotRegex(stages[:stages.index('checkout-application.sh')], r'credentialsId:|credentials\(')

    def test_delivery_checks_the_pin_before_it_selects_the_release_and_keeps_its_own_scripts(self):
        text = (ROOT / 'services/jenkins/Jenkinsfile.delivery').read_text()
        order = [text.index(part) for part in (
            'rm -rf "$CI_WORK_ROOT"', 'checkout-application.sh main', 'check-release',
            'git -C "$BATTLEFIELD_APPLICATION_DIR" checkout --quiet --detach "$RELEASE_REVISION"', 'delivery/scripts/deploy.sh')]
        self.assertEqual(order, sorted(order))
        self.assertNotIn('sh \'git checkout', text)


class ApplicationTests(unittest.TestCase):
    """What this repository gives the application's own pipelines must fit them."""
    def test_the_assurance_job_offers_only_modes_that_its_pipeline_has(self):
        def modes(pattern, path):
            return re.findall(r"'([^']+)'", re.search(pattern, path.read_text(), re.M).group(1))

        definition = ROOT / 'services/jenkins/assurance.groovy'
        offered = modes(r"choiceParam\('MODE', \[([^\]]+)\]", definition)
        self.assertLessEqual(set(offered), set(modes(r'^def MODES = \[([^\]]+)\]', APPLICATION / 'infra/jenkins/Jenkinsfile.assurance')))
        # Production is not kept running, so a schedule would only fail.
        self.assertNotIn('triggers', definition.read_text())

    def test_the_go_of_the_agent_can_build_the_backend(self):
        def version(text):
            return tuple(map(int, text.split('.')))

        minimum = re.search(r'^go ([\d.]+)$', (APPLICATION / 'backend/go.mod').read_text(), re.M).group(1)
        lock = json.loads((ROOT / 'services/jenkins/controller-lock.json').read_text())
        self.assertGreaterEqual(version(lock['go']['version']), version(minimum))


if __name__ == '__main__':
    unittest.main()
