#!/usr/bin/env python3
"""Measure on K3s which connections the production network policies let through.

Starts the production K3s version in a disposable container. Small web servers take the place of
the real pods, with the labels and ports from the manifests, and each pod tries every port of every
other pod, without the policies and with them. Then a stand-in for the migration Job connects to
PostgreSQL once per start, as the migration does. Needs Docker with privileged containers,
kubectl, internet access for two images, and PyYAML. Changes no other cluster.
"""
import argparse
import json
from pathlib import Path
import signal
import subprocess
import sys
sys.dont_write_bytecode = True
import time

import cluster_workloads as cluster

K3S = 'rancher/k3s:v1.35.8-k3s1@sha256:59fe491fd3b73204e499e40b325240d85c42c7189c3ae50150d37b78243f3b32'
BUSYBOX = 'busybox@sha256:dc88b80842580654294472735332ec7c7789a4010ec9a68b69f9b88c19abede6'
GATEWAY = 'envoy-gateway-system'
# Pods that no rule names. The last one copies the log collector's labels into another namespace.
STRANGERS = [
    {'name': 'stranger', 'namespace': cluster.NAMESPACE, 'labels': {'app': 'stranger'}, 'ports': {}},
    {'name': 'stranger', 'namespace': 'default', 'labels': {'app': 'stranger'}, 'ports': {}},
    {'name': 'impostor', 'namespace': 'default', 'labels': cluster.launch.monitoring('fluent-bit', 'logging')['podSelector']['matchLabels'], 'ports': {}},
]


def run(*command, document=None, check=True, timeout=180):
    return subprocess.run(command, input=json.dumps(document) if document else None, text=True,
                          capture_output=True, check=check, timeout=timeout).stdout


def stand_in(pod):
    """A pod that answers on each port with its own name."""
    serve = ''.join(f'httpd -p {port} -h /tmp; ' for port in pod['ports'].values())
    return {'apiVersion': 'v1', 'kind': 'Pod',
            'metadata': {'name': pod['name'], 'namespace': pod['namespace'], 'labels': pod['labels']},
            'spec': {'terminationGracePeriodSeconds': 0, 'automountServiceAccountToken': False, 'containers': [{
                'name': 'stand-in', 'image': BUSYBOX,
                'command': ['sh', '-c', f"echo {pod['name']} >/tmp/index.html; {serve}exec sleep infinity"]}]}}


def one_attempt(job, address):
    """The migration Job with a command that connects to PostgreSQL once and fails if that does."""
    job['metadata'] = {'name': 'one-attempt', 'namespace': cluster.NAMESPACE}
    job['spec']['template']['spec'] = {
        'restartPolicy': job['spec']['template']['spec']['restartPolicy'], 'automountServiceAccountToken': False,
        'containers': [{'name': 'stand-in', 'image': BUSYBOX, 'command': ['nc', '-z', '-w', '1', address, '5432']}]}
    return job


class Cluster:
    container = None

    def kubectl(self, *arguments, **options):
        return run('docker', 'exec', '-i', self.container, 'kubectl', *arguments, **options)

    def start(self):
        # Created first, so that the ID is known to remove() before anything runs.
        self.container = run('docker', 'create', '--privileged', K3S, 'server',
                             '--disable=traefik,servicelb,metrics-server,local-storage').strip()
        run('docker', 'start', self.container)
        deadline = time.monotonic() + 120
        while 'default' not in self.kubectl('get', 'serviceaccount', '--output=name', check=False):
            if time.monotonic() > deadline:
                raise RuntimeError('K3s did not start:\n' + run('docker', 'logs', '--tail=20', self.container))
            time.sleep(2)

    def create(self, pods):
        namespaces = sorted({pod['namespace'] for pod in pods} - {'default'})
        self.kubectl('apply', '-f', '-', document={'apiVersion': 'v1', 'kind': 'List', 'items': [
            {'apiVersion': 'v1', 'kind': 'Namespace', 'metadata': {'name': name}} for name in namespaces]})
        self.kubectl('apply', '-f', '-', document={'apiVersion': 'v1', 'kind': 'List', 'items': [stand_in(pod) for pod in pods]})
        for namespace in [*namespaces, 'default']:
            self.kubectl('wait', '--namespace', namespace, '--for=condition=Ready', 'pod', '--all', '--timeout=150s')
        listed = json.loads(self.kubectl('get', 'pods', '--all-namespaces', '--output=json'))['items']
        addresses = {(item['metadata']['namespace'], item['metadata']['name']): item['status'].get('podIP') for item in listed}
        return [{**pod, 'address': addresses[pod['namespace'], pod['name']]} for pod in pods]

    def remove(self):
        if self.container:
            run('docker', 'rm', '--force', '--volumes', self.container)

    def connections(self, pods):
        """Every (sender, receiver, port) that answers, measured from inside each sender at once."""
        targets = [(f"{pod['address']}:{port}", label(pod), port) for pod in pods for port in pod['ports'].values()]
        script = ''.join(f'(wget -q -T 3 -O /dev/null http://{address}/index.html && echo {address}) & '
                         for address, _, _ in targets) + 'wait'
        running = [(pod, subprocess.Popen(
            ['docker', 'exec', self.container, 'kubectl', 'exec', '--namespace', pod['namespace'], pod['name'], '--', 'sh', '-c', script],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)) for pod in pods]
        found = set()
        for pod, process in running:
            answered = process.communicate(timeout=60)[0].split()
            found |= {(label(pod), receiver, port) for address, receiver, port in targets if address in answered}
        return without_self(found)


def label(pod):
    return f"{pod['namespace']}/{pod['name']}"


def without_self(connections):
    return {connection for connection in connections if connection[0] != connection[1]}


def describe(connections):
    return ''.join(f'  {sender} -> {receiver}:{port}\n' for sender, receiver, port in sorted(connections)) or '  none\n'


def rehearse(kubernetes):
    documents = cluster.documents()
    gateway = {'name': 'gateway', 'namespace': GATEWAY, 'ports': {}, 'labels': cluster.launch.GATEWAY['podSelector']['matchLabels']}
    pods = kubernetes.create([*cluster.workloads(documents), gateway, *STRANGERS])
    everything = without_self({(label(sender), label(receiver), port)
                               for sender in pods for receiver in pods for port in receiver['ports'].values()})
    before = kubernetes.connections(pods)
    if before != everything:
        raise RuntimeError('Without policies every connection must work. Missing:\n' + describe(everything - before))
    print(f'Without policies: all {len(everything)} connections work.')

    policies = cluster.launch.network_policies() + cluster.resources('NetworkPolicy', documents)
    for policy in policies:
        policy['metadata']['namespace'] = cluster.NAMESPACE
    kubernetes.kubectl('apply', '-f', '-', document={'apiVersion': 'v1', 'kind': 'List', 'items': policies})
    expected = without_self({(label(sender), label(receiver), port)
                             for sender in pods for receiver in pods for port in receiver['ports'].values()
                             if receiver['namespace'] != cluster.NAMESPACE
                             or any(cluster.admits(policy, sender, receiver, port) for policy in policies)})
    deadline = time.monotonic() + 60
    while (after := kubernetes.connections(pods)) != expected and time.monotonic() < deadline:
        time.sleep(3)
    if after != expected:
        raise RuntimeError(f'Open against the policies:\n{describe(after - expected)}Closed against the policies:\n{describe(expected - after)}')
    inside = {connection for connection in after if connection[1].startswith(cluster.NAMESPACE + '/')}
    print(f'With policies: {len(inside)} connections into {cluster.NAMESPACE} work and {len(everything) - len(after)} are refused. Open:')
    print(describe(inside), end='')

    database, = [pod for pod in pods if pod['name'] == 'battlefield-postgres']
    kubernetes.kubectl('apply', '-f', '-', document=one_attempt(cluster.migration(), database['address']))
    kubernetes.kubectl('wait', '--namespace', cluster.NAMESPACE, '--for=condition=Complete', 'job/one-attempt', '--timeout=60s')
    print('A new pod that connects to PostgreSQL once per start gets through.')


if __name__ == '__main__':
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    version = json.loads((cluster.ROOT / 'foundation/k3s/pins.json').read_text())['k3s']['version']
    if version.replace('+', '-') not in K3S:
        sys.exit(f'This rehearsal uses another K3s than production ({version}). Update K3S.')
    # Without a handler, a termination would leave the privileged container behind.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    kubernetes = Cluster()
    try:
        kubernetes.start()
        rehearse(kubernetes)
    except (RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(f"{error}\n{getattr(error, 'stderr', '') or ''}")
    finally:
        kubernetes.remove()
