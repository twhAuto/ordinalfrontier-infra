#!/usr/bin/env python3
"""The admission policy accepts the images of each trusted key in a real cluster, refuses each kind of bad image, and says why.

Makes its own kind cluster, installs Kyverno and the policy there with the real
apply-kyverno-policy.sh, creates one Pod for each image, and deletes the cluster again. It does so
with the Kyverno version that the script installs on kind, and then with the one of the K3s platform.
Needs Docker, kind, kubectl, Node.js and internet access, and takes several minutes. The report is
artifacts/image-rejection/admission.json.
"""
import hashlib
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
import urllib.request

from signed_images import AI_MANIFEST, PROVENANCE, REPOSITORY, ROOT, SBOM, TOOLS, SignedImages, run

REPORT = ROOT / 'artifacts/image-rejection/admission.json'
POLICY = 'battlefield-verified-images'
# For each case: the image, whether the Pod names its digest or its tag, and the reason for the refusal.
CASES = {
    'unsigned image': ('unsigned', '@', 'no signatures found'),
    'tag of an unsigned image': ('unsigned', ':', 'no signatures found'),
    'signed with another key': ('other-key', '@', 'no matching signatures: error verifying bundle: comparing public key PEMs'),
    'attestation missing': ('attestation-missing', '@', 'not found for predicate type ' + SBOM),
    'attestation changed': ('attestation-changed', '@', 'not found for predicate type ' + PROVENANCE),
    'attestation of another image': ('attestation-of-another-image', '@', 'not found for predicate type ' + AI_MANIFEST),
}
# Kyverno trusts the log of this test, not the public one. The policy itself stays as it is.
TRUST_TEST_LOG = {'spec': {'template': {'spec': {
    'volumes': [{'name': 'test-log', 'configMap': {'name': 'test-log'}}],
    'containers': [{'name': 'kyverno', 'volumeMounts': [{'name': 'test-log', 'mountPath': '/test-log'}],
                    'env': [{'name': name, 'value': '/test-log/log.pub'} for name in ('SIGSTORE_REKOR_PUBLIC_KEY', 'SIGSTORE_CT_LOG_PUBLIC_KEY_FILE')]}]}}}}


class Cluster:
    def __init__(self, directory):
        self.directory, self.name = Path(directory), 'image-admission-' + secrets.token_hex(4)
        self.context, self.kubeconfig = 'kind-' + self.name, self.directory / 'kubeconfig'

    def __enter__(self):
        try:
            run('kind', 'create', 'cluster', '--name', self.name, '--kubeconfig', str(self.kubeconfig), '--wait', '180s')
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        subprocess.run(['kind', 'delete', 'cluster', '--name', self.name, '--kubeconfig', str(self.kubeconfig)], check=False)

    def command(self, *arguments, **options):
        return subprocess.run(['kubectl', '--kubeconfig', str(self.kubeconfig), '--context', self.context, *arguments],
                              capture_output=True, text=True, check=False, **options)

    def kubectl(self, *arguments, **options):
        result = self.command(*arguments, **options)
        if result.returncode:
            raise RuntimeError(f'kubectl {arguments[:3]} failed: {result.stderr}')
        return result.stdout

    def install_policy(self, images):
        """Run the real installer against this cluster, registered the way an operator registers one."""
        profile = self.directory / 'deployment.env'
        profile.write_text(f'''BF_ENV=dev
BF_DRIVER=kind
BF_CONTEXT={self.context}
BF_CLUSTER={self.name}
BF_UID={self.kubectl('get', 'namespace', 'kube-system', '--output', 'jsonpath={.metadata.uid}')}
BF_DOCKER_HOST={images.env.get('DOCKER_HOST', 'unix:///var/run/docker.sock')}
BF_URL=http://127.0.0.1
BF_KUBECONFIG={self.kubeconfig}
''')
        run('bash', str(ROOT / 'delivery/scripts/apply-kyverno-policy.sh'), env=images.env | {
            'DEPLOY_ENV': 'dev', 'BATTLEFIELD_ENV_FILE': str(profile), 'COSIGN_PUBLIC_KEY_FILE': str(images.public_key),
            'PUBLISHED_BACKEND_IMAGE': f'{images.address}/{REPOSITORY}', 'PUBLISHED_FRONTEND_IMAGE': f'{images.address}/test/frontend'})

    def trust_test_log(self, images):
        self.kubectl('--namespace', 'kyverno', 'create', 'configmap', 'test-log', f"--from-file={images.directory / 'trust/log.pub'}")
        self.kubectl('--namespace', 'kyverno', 'patch', 'deployment', 'kyverno-admission-controller', '--patch', json.dumps(TRUST_TEST_LOG))
        self.wait_for_kyverno()

    def wait_for_kyverno(self):
        self.kubectl('--namespace', 'kyverno', 'rollout', 'status', 'deployment/kyverno-admission-controller', '--timeout=300s')
        self.kubectl('wait', '--for=condition=Ready', f'clusterpolicy/{POLICY}', '--timeout=120s')

    def install_platform_kyverno(self):
        """Replace Kyverno with the version that the K3s platform runs."""
        pin = json.loads((ROOT / 'foundation/k3s/pins.json').read_text())['kyverno']
        with urllib.request.urlopen(pin['url'], timeout=120) as response:
            manifest = response.read()
        if hashlib.sha256(manifest).hexdigest() != pin['sha256']:
            raise RuntimeError('The Kyverno manifest does not match foundation/k3s/pins.json')
        self.kubectl('apply', '--server-side', '--force-conflicts', '--filename', '-', input=manifest.decode())
        self.wait_for_kyverno()
        return pin['version']

    def create_pod(self, name, image):
        """Try to create a Pod; returns the image it was admitted with, or None and the refusal."""
        pod = {'apiVersion': 'v1', 'kind': 'Pod', 'metadata': {'name': name, 'namespace': 'battlefield'}, 'spec': {
            # It is never scheduled: admission is the whole test.
            'nodeSelector': {'image-admission.test/none': 'none'}, 'containers': [{'name': 'app', 'image': image}]}}
        for _ in range(60):
            result = self.command('create', '--filename', '-', '--output', 'json', input=json.dumps(pod))
            # A new Kyverno Pod is ready before the cluster routes to it. That refusal says nothing about the image.
            if 'failed calling webhook' not in result.stderr:
                break
            time.sleep(1)
        if result.returncode:
            return None, ' '.join(result.stderr.split())
        return json.loads(result.stdout)['spec']['containers'][0]['image'], ''

    def check(self, images, digests, version):
        """Create a Pod for each image, and compare the outcome with what the policy must do."""
        report, by_tag = [], f'{images.address}/{REPOSITORY}:'
        pinned = by_tag + 'accepted@' + digests['accepted']
        good = {'good image': (images.reference(digests['accepted']),) * 2, 'tag of a good image': (by_tag + 'accepted', pinned),
                'good image of the next key': (images.reference(digests['accepted-next-key']),) * 2,
                # The policy asks for one trusted key per piece of evidence. Only the delivery check wants the same key for all.
                'signed and attested with two trusted keys': (images.reference(digests['mixed-keys']),) * 2}
        for number, (case, (image, expected)) in enumerate(good.items()):
            admitted, refusal = self.create_pod(f'good-{number}', image)
            report.append({'kyverno': version, 'case': case, 'expected': f'admitted as {expected}', 'admitted_as': admitted,
                           'refusal': refusal, 'passed': admitted == expected})
        for number, (case, (name, form, reason)) in enumerate(CASES.items()):
            admitted, refusal = self.create_pod(f'bad-{number}', images.reference(digests[name]) if form == '@' else by_tag + name)
            report.append({'kyverno': version, 'case': case, 'expected': f'refused: {reason}', 'admitted_as': admitted, 'refusal': refusal,
                           'passed': not admitted and all(text in refusal for text in ('denied the request', POLICY, reason))})
        self.kubectl('--namespace', 'battlefield', 'delete', 'pods', '--all', '--now')
        return report


def main():
    with tempfile.TemporaryDirectory(prefix='image-admission-') as directory, SignedImages(directory) as images:
        digests = images.prepare()
        with Cluster(directory) as cluster:
            images.join('kind')
            cluster.kubectl('create', 'namespace', 'battlefield')
            cluster.install_policy(images)
            cluster.trust_test_log(images)
            report = cluster.check(images, digests, TOOLS['KYVERNO_VERSION'])
            report += cluster.check(images, digests, cluster.install_platform_kyverno())
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2) + '\n')
    for item in report:
        print('ok  ' if item['passed'] else 'FAIL', item['kyverno'], item['case'], '' if item['passed'] else json.dumps(item, indent=2))
    sys.exit(0 if all(item['passed'] for item in report) else 1)


if __name__ == '__main__':
    main()
