#!/usr/bin/env python3
"""The Jenkins jobs of this repository: what they may read, and that they cannot change production."""
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('seed_checks', ROOT / 'scripts/infra/seed-checks.py')
checks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checks)
seed = checks.seed
PIPELINE = (ROOT / 'infra/jenkins/Jenkinsfile.check').read_text()
FOLDER = 'job/ordinalfrontier-operations'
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
        checks.seed_checks(client)
    plugins.assert_called_once_with(client)
    validate.assert_called_once_with(client, 'Jenkinsfile')


class SeedTests(unittest.TestCase):
    def test_creates_the_folder_first_and_touches_nothing_of_the_game(self):
        client = Client()
        run_seed(client)
        self.assertEqual(client.writes[0], 'createItem?name=ordinalfrontier-operations')
        jobs = {f'{FOLDER}/job/{name}' for name in ('host', 'vm', 'k3s', 'cli', 'observability')}
        self.assertEqual(set(client.items), {FOLDER, 'job/ordinalfrontier-infra'} | jobs)

    def test_a_second_run_updates_the_jobs_and_keeps_the_folder_with_its_credentials(self):
        client = Client()
        run_seed(client)
        client.writes.clear()
        run_seed(client)
        self.assertEqual(len(client.writes), 6)
        self.assertNotIn(FOLDER + '/config.xml', client.writes)

    def test_an_item_of_somebody_else_stops_the_run_before_any_change(self):
        for path, _, definition in checks.items():
            foreign = ET.fromstring(definition)
            foreign.find('description').text = 'by hand'
            client = Client({path: ET.tostring(foreign)})
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'unowned'):
                run_seed(client)
            self.assertEqual(client.writes, [])

    def test_check_jobs_read_main_of_this_repository_and_offer_only_reads(self):
        for name in seed.COMPONENTS:
            job = ET.fromstring(checks.job_xml(name))
            with self.subTest(job=name):
                self.assertEqual(job.findtext('.//hudson.plugins.git.UserRemoteConfig/url'), REPOSITORY)
                self.assertEqual(job.findtext('.//hudson.plugins.git.BranchSpec/name'), '*/main')
                self.assertEqual(job.findtext('definition/scriptPath'), 'infra/jenkins/Jenkinsfile.check')
                self.assertEqual([item.tag for item in job.find('.//parameterDefinitions')], ['hudson.model.ChoiceParameterDefinition'])
                self.assertEqual([item.text for item in job.iter('string')], ['verify', 'plan'])
                self.assertEqual(job.find('triggers').findall('*'), [])

    def test_pull_requests_build_outside_the_folder_and_never_from_forks(self):
        job = ET.fromstring(checks.PULL_REQUEST_JOB)
        source = job.find('.//source')
        self.assertEqual((source.findtext('repoOwner'), source.findtext('repository'), source.findtext('repositoryUrl')),
                         ('twhAuto', 'ordinalfrontier-infra', REPOSITORY))
        self.assertEqual([trait.tag.rsplit('.', 1)[-1] for trait in source.find('traits')], ['OriginPullRequestDiscoveryTrait'])


class PipelineTests(unittest.TestCase):
    def test_the_check_pipeline_can_only_verify_or_plan(self):
        self.assertIn("choices: ['verify', 'plan']", PIPELINE)
        self.assertIn("def action = params.ACTION == 'plan' ? 'plan' : 'verify'", PIPELINE)
        self.assertEqual(re.findall(r'PLATFORM_ACTION=([^"]+)"', PIPELINE), ['${action}'])
        self.assertNotRegex(PIPELINE, r'\b(apply|input|authorize|rollout)\b')

    def test_it_holds_the_production_lock_and_checks_its_place_before_it_reads_credentials(self):
        order = [PIPELINE.index(text) for text in (
            "lock(resource: 'battlefield-production-platform')", 'timeout(', 'env.JOB_NAME ==~', 'env.CHANGE_ID',
            'checkout scm', 'credentialsId:')]
        self.assertEqual(order, sorted(order))
        self.assertIn("'ordinalfrontier-operations/(" + '|'.join(seed.COMPONENTS) + ")'", PIPELINE)

    def test_every_pipeline_that_can_change_production_refuses_the_new_folder(self):
        pipelines = {path.name: path.read_text() for path in (ROOT / 'infra/jenkins').glob('Jenkinsfile.*')}
        pipelines.pop('Jenkinsfile.check')
        self.assertEqual(len(pipelines), 7)
        for name, text in pipelines.items():
            self.assertRegex(text, r"if \(env\.JOB_NAME != 'battlefield-platform/[a-z0-9]+' \|\| env\.CHANGE_ID\)", name)


    def test_jobs_that_need_the_application_check_it_out_before_they_read_credentials(self):
        for name, state in {'cli': 'pinned', 'load': 'pinned', 'observability': 'pinned', 'delivery': 'main'}.items():
            text = (ROOT / 'infra/jenkins' / ('Jenkinsfile.' + name)).read_text()
            order = [text.index(part) for part in (
                'env.CHANGE_ID', 'deleteDir()', 'env.BATTLEFIELD_APPLICATION_DIR = ',
                './scripts/ci/checkout-application.sh ' + state)]
            with self.subTest(pipeline=name):
                self.assertEqual(order, sorted(order))
                self.assertEqual(text.count('checkout-application.sh'), 1)
                stages = text[text.index('stages {'):]
                self.assertNotRegex(stages[:stages.index('checkout-application.sh')], r'credentialsId:|credentials\(')

    def test_delivery_checks_the_pin_before_it_selects_the_release_and_keeps_its_own_scripts(self):
        text = (ROOT / 'infra/jenkins/Jenkinsfile.delivery').read_text()
        order = [text.index(part) for part in (
            'rm -rf "$CI_WORK_ROOT"', 'checkout-application.sh main', 'check-release',
            'git -C "$BATTLEFIELD_APPLICATION_DIR" checkout --quiet --detach "$RELEASE_REVISION"', 'scripts/cd/deploy.sh')]
        self.assertEqual(order, sorted(order))
        self.assertNotIn('sh \'git checkout', text)


class PlannedChangesTests(unittest.TestCase):
    def read(self, component, report):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'plan.json'
            path.write_text(json.dumps(report))
            return subprocess.run([sys.executable, str(ROOT / 'scripts/ci/planned-changes.py'), component, str(path)],
                                  capture_output=True, text=True)

    def test_each_kind_of_report(self):
        task = {'task': 'Install the guard', 'status': 'ok', 'changed': True}
        for component, changed, unchanged, line in (
                ('host', {'tasks': [task]}, {'tasks': [task | {'changed': False}]}, 'Install the guard'),
                ('k3s', {'tasks': [task]}, {'tasks': [task | {'changed': False}]}, 'Install the guard'),
                ('vm', {'changes': [{'actions': ['delete', 'create'], 'address': 'libvirt_domain.k3s'}]}, {'changes': []},
                 'delete and create libvirt_domain.k3s'),
                ('cli', {'repairs': ['upgrade-worker']}, {'repairs': []}, 'upgrade-worker'),
                ('observability', {'changes': {'Deployment battlefield/x': 'change'}, 'kibana': 'unchanged'},
                 {'changes': {}, 'kibana': 'unchanged'}, 'change Deployment battlefield/x'),
                ('observability', {'changes': {}, 'kibana': 'setup'}, {'changes': {}, 'kibana': 'unchanged'}, 'Kibana setup: setup')):
            with self.subTest(component=component, line=line):
                found = self.read(component, {'action': 'plan'} | changed)
                self.assertEqual((found.returncode, found.stdout), (3, f'Planned changes:\n  {line}\n'), found.stderr)
                found = self.read(component, {'action': 'plan'} | unchanged)
                self.assertEqual((found.returncode, found.stdout), (0, 'Planned changes: none\n'), found.stderr)

    def test_a_report_it_cannot_read_is_an_error_and_not_an_empty_plan(self):
        for component, report in (('host', {'action': 'plan'}), ('vm', {'action': 'plan', 'tasks': []}),
                                  ('observability', {'action': 'plan', 'changes': {}}), ('cli', {'action': 'verify', 'repairs': []}),
                                  ('delivery', {'action': 'plan'})):
            with self.subTest(component=component):
                found = self.read(component, report)
                self.assertNotIn(found.returncode, (0, 3))
                self.assertNotIn('none', found.stdout)


if __name__ == '__main__':
    unittest.main()
