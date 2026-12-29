#!/usr/bin/env python3
"""Check the on-demand report of stale image pins with a synthetic docker command."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PINNED = 'sha256:' + 'a' * 64
MOVED = 'sha256:' + 'b' * 64


class ImagePinReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        script = self.root / 'scripts/dev/check-image-pins.py'
        script.parent.mkdir(parents=True)
        shutil.copy2(ROOT / 'scripts/dev/check-image-pins.py', script)
        self.script = script
        self.versions = self.root / 'scripts/ci/tool-versions.env'
        self.versions.parent.mkdir()
        self.versions.write_text(f'KIND_VERSION=v0.32.0\nCOSIGN_IMAGE=ghcr.io/sigstore/cosign:v3@{PINNED}\n')
        self.manifest = self.root / 'services/observability/grafana/deployment.yaml'
        self.manifest.parent.mkdir(parents=True)
        self.manifest.write_text(f'        - image: "grafana/grafana:13@{PINNED}"\n          image: application-backend:dev\n')
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        docker = bin_dir / 'docker'
        # Prints the digest configured for a reference; an unknown reference fails.
        docker.write_text('#!/usr/bin/env python3\nimport os, sys\n'
                          "digests = dict(item.split('=', 1) for item in os.environ['DIGESTS'].split(','))\n"
                          "reference = sys.argv[-1]\n"
                          "if sys.argv[1:4] != ['buildx', 'imagetools', 'inspect'] or reference not in digests:\n"
                          "    sys.exit(1)\n"
                          "print(f'Name:      {reference}\\nMediaType: application/vnd.oci.image.index.v1+json\\nDigest:    {digests[reference]}')\n")
        docker.chmod(0o755)
        self.env = {**os.environ, 'PATH': str(bin_dir) + os.pathsep + os.environ['PATH']}

    def run_check(self, digests):
        self.env['DIGESTS'] = ','.join(f'{ref}={digest}' for ref, digest in digests.items())
        return subprocess.run([str(self.script)], env=self.env, capture_output=True, text=True, timeout=10)

    def test_current_pins_pass_without_edits(self):
        before = self.versions.read_text(), self.manifest.read_text()
        result = self.run_check({'ghcr.io/sigstore/cosign:v3': PINNED, 'grafana/grafana:13': PINNED})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count('CURRENT'), 2)
        self.assertEqual((self.versions.read_text(), self.manifest.read_text()), before)

    def test_moved_tag_is_reported_stale(self):
        result = self.run_check({'ghcr.io/sigstore/cosign:v3': PINNED, 'grafana/grafana:13': MOVED})
        self.assertEqual(result.returncode, 1)
        self.assertIn('CURRENT    scripts/ci/tool-versions.env:2 ghcr.io/sigstore/cosign:v3', result.stdout)
        self.assertIn(f'STALE      services/observability/grafana/deployment.yaml:1 grafana/grafana:13 pinned {PINNED}, tag now {MOVED}',
                      result.stdout)

    def test_unresolvable_tag_fails(self):
        result = self.run_check({'grafana/grafana:13': PINNED})
        self.assertEqual(result.returncode, 2)
        self.assertIn('UNRESOLVED scripts/ci/tool-versions.env:2 ghcr.io/sigstore/cosign:v3', result.stderr)

    def test_no_pins_fails(self):
        self.versions.write_text('')
        self.manifest.write_text('')
        self.assertEqual(self.run_check({}).returncode, 2)

    def test_missing_docker_reports_unresolved(self):
        self.env['PATH'] = str(self.root / 'empty-bin')
        result = subprocess.run([sys.executable, str(self.script)], env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr.count('UNRESOLVED'), 2)

    def test_timed_out_lookup_reports_unresolved_and_checks_remaining_pins(self):
        spec = importlib.util.spec_from_file_location('pins', self.script)
        pins = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pins)
        calls = []

        def run(arguments, **_):
            calls.append(arguments[-1])
            if arguments[-1] == 'ghcr.io/sigstore/cosign:v3':
                raise subprocess.TimeoutExpired(arguments, pins.RESOLVE_TIMEOUT_SECONDS)
            return subprocess.CompletedProcess(arguments, 0, f'Digest:    {PINNED}\n', '')
        with mock.patch.object(pins.subprocess, 'run', run), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(pins.main(), 2)
        self.assertEqual(calls, ['ghcr.io/sigstore/cosign:v3', 'grafana/grafana:13'])
        self.assertIn('UNRESOLVED scripts/ci/tool-versions.env:2 ghcr.io/sigstore/cosign:v3', errors.getvalue())


if __name__ == '__main__':
    unittest.main()
