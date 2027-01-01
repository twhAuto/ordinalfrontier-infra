"""What runs in the cluster, read from the manifests of this repository and of the application.

The network policies and the pods that they name live in different files. Their CI test and their
rehearsal compare the two through this module. Requires PyYAML.
"""
import argparse
import contextlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import tempfile

import yaml

ROOT = Path(__file__).resolve().parents[2]
NAMESPACE = 'battlefield'
SCRAPED = 'prometheus.io/'

spec = importlib.util.spec_from_file_location('launch', ROOT / 'delivery/scripts/render-limited-launch.py')
launch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(launch)


def tunnel():
    """The tunnel's Deployment, which no manifest holds because delivery renders it."""
    with tempfile.TemporaryDirectory() as out:
        launch.render(argparse.Namespace(
            output=out, hostname='play.example.com', team='ci', audience='a' * 64,
            tunnel_id='12345678-1234-1234-1234-123456789012',
            cloudflared_image='cloudflare/cloudflared@sha256:' + 'b' * 64))
        return yaml.safe_load((Path(out) / 'tunnel.json').read_text())['items']


@contextlib.contextmanager
def staged():
    """The manifests of both repositories in one folder, as a delivery stages them."""
    with tempfile.TemporaryDirectory() as out:
        subprocess.run(['bash', '-ec', 'project_dir="$1"; source "$1/delivery/lib/application-files.sh"; stage_manifests "$2"',
                        'stage', str(ROOT), out], check=True)
        yield out


def migration():
    """The migration Job that a production delivery applies."""
    with staged() as out:
        job, = yaml.safe_load_all(subprocess.run(['kubectl', 'kustomize', f'{out}/environments/production/migration'],
                                                 text=True, stdout=subprocess.PIPE, check=True).stdout)
    return job


def documents():
    with staged() as out:
        # Base manifests only: overlays change storage and images, not labels or ports.
        files = [path for folder in ('services', 'infra') for path in sorted(Path(out, folder).rglob('*.yaml'))]
        found = [document for path in files for document in yaml.safe_load_all(path.read_text()) if document]
    return found + tunnel()


def resources(kind, found):
    return [document for document in found if isinstance(document, dict) and document.get('kind') == kind]


def workloads(found):
    """Name, namespace, labels, ports and scraped port of every pod that the manifests create."""
    pods = []
    for kind in ('Deployment', 'StatefulSet', 'DaemonSet', 'Job'):
        for document in resources(kind, found):
            template = document['spec']['template']
            metadata = template['metadata']
            annotations = metadata.get('annotations') or {}
            pods.append({
                'name': document['metadata']['name'],
                # The collector's kustomization sets its namespace, not the manifest.
                'namespace': 'battlefield-logging' if kind == 'DaemonSet' else NAMESPACE,
                'labels': metadata['labels'],
                'ports': {port.get('name', port['containerPort']): port['containerPort']
                          for container in template['spec']['containers'] for port in container.get('ports') or []},
                # Services that the pod's own manifest calls, for example in a script.
                'calls': sorted({(service, int(port)) for service, port in re.findall(
                    r'http://(battlefield-[a-z-]+):(\d+)', json.dumps(template['spec']))}),
                'scraped': int(annotations[SCRAPED + 'port']) if annotations.get(SCRAPED + 'scrape') == 'true' else None,
            })
    return pods


def selects(selector, labels):
    return all(labels.get(key) == value for key, value in (selector or {}).get('matchLabels', {}).items())


def admits(policy, sender, receiver, port):
    """Whether a policy lets the sender open the port. Covers the peers that the policies use."""
    if receiver['namespace'] != NAMESPACE or not selects(policy['spec']['podSelector'], receiver['labels']):
        return False
    for rule in policy['spec']['ingress']:
        if port not in [allowed['port'] for allowed in rule['ports']]:
            continue
        for peer in rule['from']:
            namespaces = peer.get('namespaceSelector')
            same = (selects(namespaces, {'kubernetes.io/metadata.name': sender['namespace']}) if namespaces
                    else sender['namespace'] == NAMESPACE)
            if same and selects(peer['podSelector'], sender['labels']):
                return True
    return False
