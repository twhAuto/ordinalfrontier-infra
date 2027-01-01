#!/usr/bin/env python3
"""The delivery check accepts the images of each trusted key, refuses each kind of bad image, and says why.

Runs the real verify-registry-images.sh and Cosign on images signed here. Needs Docker. The report is
artifacts/image-rejection/registry.json, which Jenkins keeps with the build.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import unittest

from signed_images import AI_MANIFEST, OTHER_REVISION, REPOSITORY, REVISION, ROOT, SignedImages

SCRIPT = ROOT / 'delivery/scripts/verify-registry-images.sh'
REPORT = ROOT / 'artifacts/image-rejection/registry.json'
# The only change to what the script runs: Cosign trusts the log of this test, not the public one.
DOCKER = '''#!/usr/bin/env bash
arguments=()
for argument in "$@"; do
  arguments+=("${argument}")
  case "${argument}" in
    run) arguments+=(--volume %s:/trust:ro) ;;
    verify|verify-attestation) arguments+=(--trusted-root /trust/trusted-root.json) ;;
  esac
done
exec %s "${arguments[@]}"
'''
# For each case: the image, the expected commit, and the reason for the refusal.
CASES = {
    'unsigned image': ('unsigned', REVISION, 'no signatures found'),
    'signed with another key': ('other-key', REVISION, 'no matching signatures: invalid signature'),
    'signed and attested with two trusted keys': ('mixed-keys', REVISION, 'none of the attestations matched the predicate type: cyclonedx, found: https://sigstore.dev/cosign/sign/v1'),
    'tag instead of a digest': ('tag', REVISION, 'Invalid backend digest reference.'),
    'signed for another commit': ('accepted', OTHER_REVISION, 'no matching signatures: missing or incorrect annotation'),
    'attestation missing': ('attestation-missing', REVISION, 'none of the attestations matched the predicate type: cyclonedx'),
    'attestation changed': ('attestation-changed', REVISION, 'none of the attestations matched the predicate type: slsaprovenance'),
    'attestation of another image': ('attestation-of-another-image', REVISION, f'none of the attestations matched the predicate type: {AI_MANIFEST}'),
}


def verify(images, reference, revision):
    with tempfile.TemporaryDirectory(dir=images.directory) as reports:
        return subprocess.run(['bash', str(SCRIPT), reference], capture_output=True, text=True, env=images.env | {
            'PATH': f"{images.directory / 'bin'}:{os.environ['PATH']}", 'COSIGN_PUBLIC_KEY_FILE': str(images.public_key),
            'VERIFY_ARTIFACT_DIR': reports, 'BACKEND_IMAGE_REVISION': revision})


class ImageRejectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Everything that needs the containers happens in this block: an interrupted unittest skips its own cleanup.
        with tempfile.TemporaryDirectory(prefix='image-rejection-') as directory, SignedImages(directory) as images:
            digests = images.prepare()
            docker = images.directory / 'bin/docker'
            docker.write_text(DOCKER % (shlex.quote(str(images.directory / 'trust')), shlex.quote(shutil.which('docker'))))
            docker.chmod(0o755)
            # The tag names the good image, so nothing but the form of that reference is wrong.
            references = {name: images.reference(digest) for name, digest in digests.items()} | {'tag': f'{images.address}/{REPOSITORY}:accepted'}
            with ThreadPoolExecutor() as pool:
                good = {name: pool.submit(verify, images, references[name], REVISION) for name in ('accepted', 'accepted-next-key')}
                bad = {case: pool.submit(verify, images, references[image], revision) for case, (image, revision, _) in CASES.items()}
            cls.good, cls.bad = ({name: result.result() for name, result in results.items()} for results in (good, bad))
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps([{'case': case, 'refused': result.returncode != 0, 'expected_reason': CASES[case][2], 'output': result.stderr.splitlines()}
                                      for case, result in cls.bad.items()], indent=2) + '\n')

    def test_the_good_image_of_each_trusted_key_passes(self):
        # Without this, a broken registry would look like a refusal of every image.
        for name, result in self.good.items():
            with self.subTest(image=name):
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('no matching signatures', result.stderr)

    def test_each_bad_image_is_refused_for_its_own_reason(self):
        for case, result in self.bad.items():
            with self.subTest(case=case):
                self.assertNotEqual(result.returncode, 0, 'The image was accepted')
                self.assertIn(CASES[case][2], result.stderr)


if __name__ == '__main__':
    unittest.main()
