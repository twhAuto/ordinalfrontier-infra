#!/usr/bin/env python3
"""Rules for every file here: pinned images, distinct container ports, and no words of the game.

The application's alerts are checked too, because their links lead to the runbooks here.

Scripts, Ansible roles and Jenkins jobs must work for any application, so they may not name a
model, a player role or a part of the game. Those values come from the application's own files.

Requires kubectl for rendering, and PyYAML.
"""
from collections import Counter
import importlib.util
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
PINNED = re.compile(r'[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}')
IMAGE = re.compile(r'''^(?:[A-Z0-9_]+_IMAGE=|[ -]*image:[ ]+)["']?([^\s"']*)''', re.M)
RUNBOOKS = 'docs/operations/incident-runbooks.md'
RUNBOOK = re.compile(rf'https://github\.com/twhAuto/ordinalfrontier-infra/blob/main/{re.escape(RUNBOOKS)}#(.+)')
AUTOMATION = re.compile(r'scripts/(?!test/|review/)|(?:foundation|services|delivery)/')
# Whole words, also inside names such as MANAGED_PLAYERS. The CLIs that this repository installs
# are programs, so "claude" alone is not a model. "Scenario" is the word for a load test, and
# nftables calls its own configuration a ruleset.
GAME_WORD = re.compile(r'''(?<![a-z])(?:players?|testers?|battles?|factions?|rulesets?
                           |sonnet|opus|haiku|fable|(?:gpt|gemini)-\d[\w.-]*)(?![a-z])''', re.I | re.X)


def tracked(*patterns):
    listed = subprocess.run(['git', 'ls-files', '-z', '--', *patterns], cwd=ROOT, capture_output=True, text=True, check=True)
    return [name for name in listed.stdout.split('\0') if name and (ROOT / name).is_file()]


def unpinned(text):
    """The images of a tool list or manifest that are not name:tag@sha256:<digest>."""
    return [image for image in IMAGE.findall(text) if not PINNED.fullmatch(image)]


def game_words(path, text):
    return sorted({word.lower() for word in GAME_WORD.findall(text)}) if AUTOMATION.match(path) else []


def broken_runbooks(rules, guide):
    """The alerts whose link does not lead to a heading of the guide.

    An alert without a link passes, because older releases have none. The application's own tests
    require one.
    """
    spec = importlib.util.spec_from_file_location('doc_links', ROOT / 'scripts/test/test-doc-links.py')
    doc_links = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(doc_links)
    headings, found = doc_links.anchors(guide), []
    for rule in (rule for group in yaml.safe_load(rules)['groups'] for rule in group['rules']):
        link = rule.get('annotations', {}).get('runbook_url')
        target = RUNBOOK.fullmatch(link or '')
        if link and not (target and target[1] in headings):
            found.append((rule['alert'], link))
    return found


def repeated_ports(manifests):
    """(workload, container, port) for each port name or number that a container declares twice.

    The API server refuses a duplicate only when it creates a workload. Applied over an existing
    workload the entries merge, and removing the duplicate later deletes the port.
    """
    found = []
    for document in filter(None, yaml.safe_load_all(manifests)):
        spec = document.get('spec') or {}
        spec = spec.get('jobTemplate', {}).get('spec', spec)
        pod = spec.get('template', {}).get('spec', spec) if document['kind'] != 'Pod' else spec
        for container in pod.get('initContainers', []) + pod.get('containers', []):
            ports = container.get('ports') or []
            declared = Counter(port['name'] for port in ports if 'name' in port)
            declared.update(f"{port['containerPort']}/{port.get('protocol', 'TCP')}" for port in ports)
            found += [(document['metadata']['name'], container['name'], port)
                      for port, count in declared.items() if count > 1]
    return found


def workload(kind, *ports):
    pod = {'template': {'spec': {'containers': [{'name': 'app', 'ports': list(ports)}]}}}
    spec = {'jobTemplate': {'spec': pod}} if kind == 'CronJob' else pod
    return yaml.safe_dump({'kind': kind, 'metadata': {'name': 'fixture'}, 'spec': spec})


class RuleTests(unittest.TestCase):
    """The rules find what they are meant to find."""
    def test_an_image_needs_a_tag_and_a_digest(self):
        digest = '@sha256:' + 'a' * 64
        self.assertEqual([], unpinned(f'# Tools\nHELM_VERSION=v3\nCOSIGN_IMAGE=ghcr.io/x/cosign:v3{digest}\n'
                                      f'        - image: "grafana/grafana:13.1.0{digest}"\n  image:\n    name: x\n'))
        self.assertEqual(['syft:v1', 'postgres:17', 'crane' + digest, ''],
                         unpinned(f'SYFT_IMAGE=syft:v1\n          image: postgres:17\n  - image: crane{digest}\nK6_IMAGE=\n'))

    def test_automation_names_no_model_role_or_game_part(self):
        text = "MANAGED_PLAYERS, '/v1/battles', 'gpt-6-sol', 'Sonnet', 'claude', replayers opusculum"
        self.assertEqual(['battles', 'gpt-6-sol', 'players', 'sonnet'], game_words('services/scripts/a.py', text))
        self.assertEqual([], game_words('scripts/test/a.py', text) + game_words('environments/local/a.yaml', text))

    def test_a_container_declares_a_port_once(self):
        health = {'name': 'health', 'containerPort': 13133}
        for kind in ('Deployment', 'CronJob'):
            self.assertEqual([('fixture', 'app', '13133/TCP')],
                             repeated_ports(workload(kind, health, {'containerPort': 13133, 'protocol': 'TCP'})))
        self.assertEqual([('fixture', 'app', 'health')],
                         repeated_ports(workload('StatefulSet', health, {'name': 'health', 'containerPort': 1})))
        self.assertEqual([], repeated_ports(workload('Deployment', {'containerPort': 53}, {'containerPort': 53, 'protocol': 'UDP'})))


    def test_an_alert_links_to_a_heading(self):
        base = 'https://github.com/twhAuto/ordinalfrontier-infra/blob/main/'
        links = {'Good': f'{base}{RUNBOOKS}#what-to-do', 'NoHeading': f'{base}{RUNBOOKS}#gone', 'NoSection': base + RUNBOOKS,
                 'OtherGuide': base + 'docs/operations/access.md#what-to-do', 'Elsewhere': 'https://example.com/guide.md#what-to-do', 'None': None}
        rules = yaml.safe_dump({'groups': [{'rules': [{'record': 'ratio'}] + [
            {'alert': name, 'annotations': {'runbook_url': link} if link else {}} for name, link in links.items()]}]})
        self.assertEqual(['NoHeading', 'NoSection', 'OtherGuide', 'Elsewhere'],
                         [name for name, _ in broken_runbooks(rules, '# Guide\n\n## What to do\n')])


class RepositoryTests(unittest.TestCase):
    def test_alerts_of_the_application_link_to_runbooks_here(self):
        application = Path(os.environ.get('BATTLEFIELD_APPLICATION_DIR', ROOT))
        rules = (application / 'infra/deploy/base/application-monitoring/alerts.yml').read_text()
        self.assertEqual([], broken_runbooks(rules, (ROOT / RUNBOOKS).read_text()))

    def test_images_are_pinned(self):
        # Images of the application are replaced with signed digests when it is deployed.
        files = tracked('scripts/ci/tool-versions.env', *(f'{folder}/*.{ending}' for folder in ('delivery', 'environments', 'services')
                                                          for ending in ('yaml', 'yml')))
        self.assertGreater(len(files), 10)
        self.assertEqual([], [(path, image) for path in files for image in unpinned((ROOT / path).read_text())])

    def test_automation_works_for_any_application(self):
        files = [path for path in tracked('scripts', 'foundation', 'services', 'delivery') if not path.endswith(('.md', '.nft'))]
        self.assertGreater(len(files), 50)
        self.assertEqual([], [(path, word) for path in files
                              for word in game_words(path, (ROOT / path).read_text(errors='ignore'))])

    def test_rendered_workloads_declare_each_port_once(self):
        with tempfile.TemporaryDirectory(prefix='bf-ports-') as directory:
            # The same staging as a delivery, which adds the application's folders.
            subprocess.run(['bash', '-ec', 'project_dir="$1"; source "$1/delivery/lib/application-files.sh"; stage_manifests "$2"',
                            'stage', str(ROOT), directory], check=True)
            rendered = 0
            for path in sorted(Path(directory).rglob('kustomization.yaml')):
                settings = yaml.safe_load(path.read_text())
                # Empty files stand in for private inputs.
                for source in (name for item in settings.get('secretGenerator', []) for name in item.get('envs', [])):
                    (path.parent / source).touch()
            for path in sorted(Path(directory).rglob('kustomization.yaml')):
                # A component only adds to a base, so it is rendered through the overlays that include it.
                if yaml.safe_load(path.read_text())['kind'] == 'Component':
                    continue
                with self.subTest(kustomization=str(path.parent.relative_to(directory))):
                    result = subprocess.run(['kubectl', 'kustomize', str(path.parent)], capture_output=True, text=True)
                    self.assertEqual(0, result.returncode, result.stderr)
                    self.assertEqual([], repeated_ports(result.stdout))
                    rendered += 1
            self.assertGreater(rendered, 10)


if __name__ == '__main__':
    unittest.main()
