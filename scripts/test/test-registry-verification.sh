#!/usr/bin/env bash
# Exercise the deployment's signature and attestation checks against Cosign-format fixtures.
set -Eeuo pipefail
project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
python3 - "${project_dir}" <<'PY'
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path(sys.argv[1])
revision = 'b' * 40
backend = 'ghcr.io/test/backend@sha256:' + 'a' * 64
frontend = 'ghcr.io/test/frontend@sha256:' + 'c' * 64
with tempfile.TemporaryDirectory(prefix='battlefield-verification-') as directory:
    tmp = Path(directory)
    project = tmp / 'project with spaces'
    for name in ('delivery/scripts/verify-registry-images.sh', 'scripts/ci/tool-versions.env'):
        target = project / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(root / name, target)
    bins = tmp / 'bin'
    bins.mkdir()
    docker = bins / 'docker'
    docker.write_text('''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
def key_file(args):
    mounted = next(part for part in args if part.endswith(':/verification-key:ro')).removesuffix(':/verification-key:ro')
    return args[args.index('--key') + 1].replace('/verification-key', mounted)
with open(os.environ['TEST_CALLS'], 'a') as log:
    log.write(json.dumps(args) + '\\n')
if 'verify' in args:
    if os.environ.get('TEST_SIGNATURE_FAILURE') == '1' or os.environ.get('TEST_KEY', '') not in open(key_file(args)).read() \
            or os.environ.get('TEST_UNSIGNED') == args[-1]:
        sys.exit(f'no matching signatures: {args[-1]}')
    legacy = '--new-bundle-format=false' in args
    revision = os.environ.get('TEST_REVISION', 'b' * 40)
    if legacy and '--annotations' in args:
        if args[args.index('--annotations') + 1] != 'revision=' + revision:
            sys.exit(1)
    # Cosign 3.0.2 bundle summaries have null optional metadata, even when
    # the command accepts an annotation argument. The legacy path retains it.
    print(json.dumps([{'optional': {'revision': revision} if legacy else None}]))
elif 'verify-attestation' in args:
    if os.environ.get('TEST_ATTESTATION_FAILURE') == '1':
        sys.exit(1)
    print('{}')
else:
    print('{}')
''')
    docker.chmod(0o755)
    key = tmp / 'key.pem'

    def public_key(name):
        return f'-----BEGIN PUBLIC KEY-----\n{name}\n-----END PUBLIC KEY-----\n'

    key.write_text(public_key('present'))
    log = tmp / 'calls'
    env = {k: v for k, v in os.environ.items() if not k.startswith(('TEST_', 'BACKEND_', 'FRONTEND_', 'VERIFY_'))}
    env.update(PATH=str(bins) + ':' + os.environ['PATH'], TEST_CALLS=str(log),
               COSIGN_PUBLIC_KEY_FILE=str(key), DOCKER_CONFIG=str(tmp))

    def run(script, args=(), success=True, **settings):
        log.write_text('')
        result = subprocess.run(['bash', str(project / script), *args],
                                env=env | settings, capture_output=True, text=True)
        assert (result.returncode == 0) == success, (result.stdout, result.stderr)
        if success:
            assert 'no matching signatures' not in result.stderr, 'a key that does not fit is no error while another one fits'
        run.messages = result.stderr
        return [json.loads(line) for line in log.read_text().splitlines()]

    verify = 'delivery/scripts/verify-registry-images.sh'
    for settings in ({}, {'BACKEND_IMAGE_REVISION': revision, 'FRONTEND_IMAGE_REVISION': revision}):
        calls = run(verify, (backend, frontend), **settings)
        signatures = [call for call in calls if 'verify' in call]
        assert len(signatures) == 2
        assert all('--new-bundle-format=false' in call for call in signatures)
        attestations = [call for call in calls if 'verify-attestation' in call]
        assert len(attestations) == 6
        assert all('--new-bundle-format=false' not in call for call in attestations)
        for component in ('backend', 'frontend'):
            report = project / f'artifacts/deployment-verification/{component}-signature.json'
            assert json.loads(report.read_text())[0]['optional']['revision'] == revision

    calls = run(verify, (backend, frontend), success=False, TEST_SIGNATURE_FAILURE='1')
    assert len(calls) == 1, 'signature failure must stop before attestations or frontend'
    for value in ('', 'short', 'x' * 40):
        calls = run(verify, (backend,), success=False, TEST_REVISION=value)
        assert not any('verify-attestation' in call for call in calls)
    run(verify, (backend,), success=False, BACKEND_IMAGE_REVISION='d' * 40)
    assert not run(verify, (backend,), success=False, BACKEND_IMAGE_REVISION='short')
    run(verify, (backend,), success=False, TEST_ATTESTATION_FAILURE='1')
    assert not run(verify, ('ghcr.io/test/backend:latest',), success=False)

    # While the signing key is replaced, the file holds the next key and the present one.
    both = tmp / 'both.pem'
    both.write_text(public_key('next') + public_key('present'))
    for fits, tries in (('next', 1), ('present', 2)):
        calls = run(verify, (backend, frontend), COSIGN_PUBLIC_KEY_FILE=str(both), TEST_KEY=fits)
        assert len([call for call in calls if 'verify' in call]) == 2 * tries
        used = {call[call.index('--key') + 1] for call in calls if 'verify-attestation' in call}
        assert used == {f'/verification-key/{tries}.pub'}, 'the attestations must come from the key of the signature'
    run(verify, (backend,), success=False, COSIGN_PUBLIC_KEY_FILE=str(both), TEST_KEY='unknown')
    run(verify, (backend, frontend), success=False, COSIGN_PUBLIC_KEY_FILE=str(both), TEST_KEY='present', TEST_UNSIGNED=frontend)
    assert frontend in run.messages and backend not in run.messages, 'only the refused image is named'
    for text in ('', 'no key'):
        both.write_text(text)
        assert not run(verify, (backend,), success=False, COSIGN_PUBLIC_KEY_FILE=str(both))

    print('Registry revision verification checks passed.')
PY
