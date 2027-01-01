"""Throw-away images with good and bad evidence, for the tests that bad images are refused.

Real Cosign signs and attests small images in a registry container, the way the application's pipeline
does: each item as a bundle and in the older layout that Kyverno reads. The keys are made here and die
with the temporary folder. A private log stands in for the public transparency log.
"""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
TOOLS = dict(re.findall(r'^([A-Z0-9_]+)=(.*)$', (ROOT / 'scripts/ci/tool-versions.env').read_text(), re.M))
REPOSITORY = 'test/backend'
REVISION, OTHER_REVISION = 'a' * 40, 'b' * 40
SBOM = 'https://cyclonedx.org/bom'
PROVENANCE = 'https://slsa.dev/provenance/v0.2'
AI_MANIFEST = 'https://autonomous-battlefield.dev/attestations/ai-manifest/v1'
# What Cosign calls each type, and a predicate that it accepts for it.
PREDICATES = {
    SBOM: ('cyclonedx', {'bomFormat': 'CycloneDX', 'specVersion': '1.6', 'components': []}),
    PROVENANCE: ('slsaprovenance', {'builder': {'id': 'https://builder.test'}, 'buildType': 'https://builder.test/image'}),
    AI_MANIFEST: (AI_MANIFEST, {'schemaVersion': 1}),
}
LAYOUTS = ((), ('--new-bundle-format=false',))
MANIFEST = 'application/vnd.oci.image.manifest.v1+json'
INDEX = 'application/vnd.oci.image.index.v1+json'


def encode(document):
    return json.dumps(document, separators=(',', ':')).encode()


def digest_of(data):
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def run(*command, **options):
    result = subprocess.run(command, capture_output=True, text=True, **options)
    if result.returncode:
        raise RuntimeError(f'{command[:3]} failed: {result.stderr}')
    return result.stdout.strip()


class SignedImages:
    """A registry of test images. Containers reach it at `address`, and this machine at `url`."""
    def __init__(self, directory):
        self.directory, self.containers = Path(directory), []
        self.password = secrets.token_hex(16)
        for name in ('docker', 'keys/trusted', 'keys/next', 'keys/other', 'predicates', 'trust', 'bin'):
            (self.directory / name).mkdir(parents=True)
        # An empty configuration, so that no login of this machine reaches a container.
        (self.directory / 'docker/config.json').write_text('{}\n')
        self.env = {name: os.environ[name] for name in ('PATH', 'HOME', 'TMPDIR', 'DOCKER_HOST') if name in os.environ}
        self.env['DOCKER_CONFIG'] = str(self.directory / 'docker')

    def __enter__(self):
        signal.signal(signal.SIGTERM, self.stop)
        try:
            self.start()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_):
        if self.containers:
            subprocess.run(['docker', 'rm', '--force', *self.containers], env=self.env, capture_output=True, check=False)

    def stop(self, *_):
        """Jenkins stops a build with SIGTERM and soon after with SIGKILL, so the containers go before anything else."""
        self.__exit__()
        sys.exit(143)

    def serve(self, port, *arguments):
        container = run('docker', 'run', '--detach', '--rm', '--publish', f'127.0.0.1::{port}', *arguments, env=self.env)
        self.containers.append(container)
        url = 'http://' + run('docker', 'port', container, f'{port}/tcp', env=self.env).splitlines()[0]
        for _ in range(100):
            try:
                with urllib.request.urlopen(url + '/', timeout=5):
                    break
            except urllib.error.HTTPError:
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError(f'{arguments[-1]} did not start: ' + run('docker', 'logs', container, env=self.env))
        return container, url

    def address_of(self, container, port, network='bridge'):
        networks = json.loads(run('docker', 'inspect', '--format', '{{json .NetworkSettings.Networks}}', container, env=self.env))
        return f"{networks[network]['IPAddress']}:{port}"

    def join(self, network):
        """Serve another Docker network as well, such as the one of a kind cluster."""
        run('docker', 'network', 'connect', network, self.registry, env=self.env)
        self.address = self.address_of(self.registry, 5000, network)

    def start(self):
        log, log_url = self.serve(3000, '--volume', f'{ROOT}/scripts/test/transparency-log.cjs:/log.cjs:ro', TOOLS['NPM_AUDIT_IMAGE'], 'node', '/log.cjs')
        self.registry, self.url = self.serve(5000, TOOLS['CRANE_IMAGE'], 'registry', 'serve', '--address', ':5000')
        self.log = 'http://' + self.address_of(log, 3000)
        # Cosign and Kyverno use plain HTTP for a private address, so this registry needs no certificate.
        self.address = self.address_of(self.registry, 5000)
        for name, path in (('trusted-root.json', '/trusted-root.json'), ('log.pub', '/api/v1/log/publicKey')):
            with urllib.request.urlopen(log_url + path, timeout=10) as response:
                (self.directory / 'trust' / name).write_bytes(response.read())
        for number, (_, predicate) in enumerate(PREDICATES.values()):
            (self.directory / f'predicates/{number}.json').write_bytes(encode(predicate))
        with ThreadPoolExecutor() as pool:
            list(pool.map(lambda owner: self.cosign('generate-key-pair', '--output-key-prefix', f'/work/keys/{owner}/cosign'), ('trusted', 'next', 'other')))
        # Two keys are trusted, as while the signing key is replaced: the next one comes first.
        self.public_key = self.directory / 'keys/cosign.pub'
        self.public_key.write_text(''.join((self.directory / f'keys/{owner}/cosign.pub').read_text() for owner in ('next', 'trusted')))

    def cosign(self, *arguments):
        return run('docker', 'run', '--rm', '--user', f'{os.getuid()}:{os.getgid()}', '--env', 'HOME=/tmp', '--env', 'COSIGN_PASSWORD',
                   '--env', 'SIGSTORE_REKOR_PUBLIC_KEY=/work/trust/log.pub', '--volume', f'{self.directory}:/work',
                   TOOLS['COSIGN_IMAGE'], *arguments, env=self.env | {'COSIGN_PASSWORD': self.password})

    # The registry's own API. Evidence is changed here the way somebody with push access could.
    def request(self, method, path, data=None, kind='application/octet-stream'):
        request = urllib.request.Request(f'{self.url}/v2/{REPOSITORY}/{path}', data, {'Content-Type': kind, 'Accept': f'{MANIFEST}, {INDEX}'}, method=method)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read()

    def read(self, path):
        return json.loads(self.request('GET', path))

    def push_blob(self, data):
        self.request('POST', f'blobs/uploads/?digest={digest_of(data)}', data)
        return {'digest': digest_of(data), 'size': len(data)}

    def push_manifest(self, manifest, tag=None):
        data = encode(manifest)
        self.request('PUT', f'manifests/{tag or digest_of(data)}', data, manifest['mediaType'])
        return {'digest': digest_of(data), 'size': len(data)}

    def push_image(self, name):
        """A new image with its own digest, also tagged with its name."""
        layer = (name + '\n').encode()
        config = {'architecture': 'amd64', 'os': 'linux', 'config': {'User': '65532'}, 'rootfs': {'type': 'layers', 'diff_ids': [digest_of(layer)]}}
        return self.push_manifest({
            'schemaVersion': 2, 'mediaType': MANIFEST,
            'config': {'mediaType': 'application/vnd.oci.image.config.v1+json', **self.push_blob(encode(config))},
            'layers': [{'mediaType': 'application/vnd.oci.image.layer.v1.tar', **self.push_blob(layer)}]}, name)['digest']

    def reference(self, digest):
        return f'{self.address}/{REPOSITORY}@{digest}'

    def publish(self, digest, layout, signer, attester):
        """Attest an image with the key of `attester`, and sign it with the key of `signer`, if any."""
        options = (*layout, '--use-signing-config=false', '--rekor-url', self.log, '--yes', '--key')
        reference = self.reference(digest)
        for number, (kind, _) in enumerate(PREDICATES.values()):
            self.cosign('attest', *options, f'/work/keys/{attester}/cosign.key', '--type', kind, '--predicate', f'/work/predicates/{number}.json', reference)
        if signer:
            self.cosign('sign', *options, f'/work/keys/{signer}/cosign.key', '--annotations', f'revision={REVISION}', reference)

    def bundles(self, tag):
        """(index entry, manifest) of each bundle that the registry lists for an image."""
        return [(entry, self.read('manifests/' + entry['digest'])) for entry in self.read(f'manifests/{tag}')['manifests']]

    def edit_attestations(self, digest, kind, edit, source=None):
        """Replace one type of attestation of an image, in both layouts.

        It becomes the one of `source`, by default the same image, with the signed bytes that `edit` returns; None leaves it out.
        """
        tag, source_tag = (name.replace(':', '-') for name in (digest, source or digest))
        found = 0

        def edited(envelope):
            nonlocal found
            found += 1
            payload = edit(base64.b64decode(envelope['payload']))
            return None if payload is None else envelope | {'payload': base64.b64encode(payload).decode()}

        attestations = self.read(f'manifests/{tag}.att')
        layers = [layer for layer in attestations['layers'] if layer['annotations']['predicateType'] != kind]
        for layer in self.read(f'manifests/{source_tag}.att')['layers']:
            if layer['annotations']['predicateType'] == kind and (envelope := edited(self.read('blobs/' + layer['digest']))):
                layers.append(layer | self.push_blob(encode(envelope)))
        self.push_manifest(attestations | {'layers': layers}, tag + '.att')

        def is_kind(manifest):
            return manifest['annotations']['dev.sigstore.bundle.predicateType'] == kind

        own = self.bundles(tag)
        entries = [entry for entry, manifest in own if not is_kind(manifest)]
        for entry, manifest in self.bundles(source_tag):
            if is_kind(manifest):
                bundle = self.read('blobs/' + manifest['layers'][0]['digest'])
                if envelope := edited(bundle['dsseEnvelope']):
                    manifest['layers'][0] |= self.push_blob(encode(bundle | {'dsseEnvelope': envelope}))
                    entries.append(entry | self.push_manifest(manifest | {'subject': own[0][1]['subject']}))
        self.push_manifest(self.read(f'manifests/{tag}') | {'manifests': entries}, tag)
        if found != 2:
            raise RuntimeError(f'Expected {kind} in both layouts, found {found}')

    def prepare(self):
        """Publish a good image for each trusted key, and bad ones with a single fault each; returns their digests."""
        # For each image: the key that signs it, and the key that attests it.
        owners = {'accepted': ('trusted', 'trusted'), 'accepted-next-key': ('next', 'next'), 'mixed-keys': ('next', 'trusted'), 'unsigned': (None, 'trusted'),
                  'other-key': ('other', 'trusted'), 'attestation-missing': ('trusted', 'trusted'), 'attestation-changed': ('trusted', 'trusted'),
                  'attestation-of-another-image': ('trusted', 'trusted')}
        images = {name: self.push_image(name) for name in owners}
        with ThreadPoolExecutor() as pool:
            # The two layouts of one image are separate entries in the registry, so they do not overwrite each other.
            for published in [pool.submit(self.publish, images[name], layout, *keys) for name, keys in owners.items() for layout in LAYOUTS]:
                published.result()

        def unchanged(payload):
            return payload

        # Writing evidence back unchanged must not break it, or the other edits would prove nothing. Each type has one bad
        # case, so a check that stops asking for a type accepts that image.
        self.edit_attestations(images['accepted'], PROVENANCE, unchanged)
        self.edit_attestations(images['attestation-missing'], SBOM, lambda _: None)
        self.edit_attestations(images['attestation-changed'], PROVENANCE, lambda payload: payload.replace(b'builder.test', b'attacker.test'))
        self.edit_attestations(images['attestation-of-another-image'], AI_MANIFEST, unchanged, source=images['accepted'])
        return images
