#!/usr/bin/env python3
"""The load test and the security scan of production: what they take from the application, who gets
the CI credential, and that a failure is reported. Docker and the cluster are stand-ins."""
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
APPLICATION = Path(os.environ.get('BATTLEFIELD_APPLICATION_DIR') or ROOT)
spec = importlib.util.spec_from_file_location('capture', ROOT / 'scripts/ops/capture-scan-traffic.py')
capture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(capture)

ORIGIN = 'https://play.example.com'
ISSUER = 'https://team.cloudflareaccess.com'
TOKEN = {'client_id': 'a' * 32 + '.access', 'client_secret': 'b' * 64, 'origin': ORIGIN}
READS = {'/v1/things': 'things'}

DOCKER = '''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
Path(os.environ['DOCKER_LOG']).write_text(json.dumps(sys.argv[1:]))
if os.environ.get('CONTAINER_EXIT'):
    sys.exit(int(os.environ['CONTAINER_EXIT']))
for mount in sys.argv:
    if mount.endswith(':/zap/wrk:rw'):
        site = os.environ.get('SCANNED_SITE', 'https://play.example.com')
        Path(mount.removesuffix(':/zap/wrk:rw'), 'zap-report.json').write_text(json.dumps({'site': [{'@name': site}]}))
'''
KUBECTL = '''#!/usr/bin/env python3
import base64, os, sys
value = 'a' * 32 + '.access' if 'BATTLEFIELD_ACCESS_CI_CLIENT_ID' in sys.argv[-1] else os.environ.get('AUTH_MODE', 'cloudflare')
print(base64.b64encode(value.encode()).decode())
'''


def application_value(name):
    """One value of application-files.sh, as the scripts read it."""
    return subprocess.run(['bash', '-c', f'source "$1"; printf "%s\\n" "${{{name}[@]}}"', '-', str(ROOT / 'scripts/lib/application-files.sh')],
                          env={**os.environ, 'BATTLEFIELD_APPLICATION_DIR': str(APPLICATION)}, capture_output=True, text=True, check=True).stdout.split()


class LauncherCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.project = self.tmp / 'project with spaces'
        for folder in ('ops', 'lib', 'ci'):
            shutil.copytree(ROOT / 'scripts' / folder, self.project / 'scripts' / folder, ignore=shutil.ignore_patterns('__pycache__'))
        (self.project / 'scripts/lib/deployment-environment.sh').write_text('battlefield_env_preflight() { :; }\n')
        # The checkout holds nothing but the scenario, so another file of the application would be missed.
        self.scenario = self.tmp / 'application' / application_value('application_load_scenario')[0]
        self.scenario.parent.mkdir(parents=True)
        self.scenario.touch()
        self.credential = self.tmp / 'access.json'
        self.write_credential()
        bins = self.tmp / 'bin'
        bins.mkdir()
        for name, text in (('docker', DOCKER), ('kubectl', KUBECTL)):
            (bins / name).write_text(text)
            (bins / name).chmod(0o755)
        self.env = {key: value for key, value in os.environ.items() if not key.startswith(('K6_', 'BATTLEFIELD_', 'SMOKE_TEST_'))}
        self.env |= {'PATH': f'{bins}:{os.environ["PATH"]}', 'DOCKER_LOG': str(self.tmp / 'docker.json'), 'DEPLOY_ENV': 'production',
                     'KUBERNETES_CONTEXT': 'test', 'KUBERNETES_NAMESPACE': 'battlefield', 'TARGET_URL': ORIGIN,
                     'BATTLEFIELD_APPLICATION_DIR': str(self.tmp / 'application'),
                     'BATTLEFIELD_ACCESS_SERVICE_TOKEN_FILE': str(self.credential)}

    def write_credential(self, **changes):
        expiry = (datetime.now(timezone.utc) + timedelta(days=90)).strftime('%Y-%m-%dT%H:%M:%SZ')
        self.credential.write_text(json.dumps(TOKEN | {'expires_at': expiry} | changes))
        self.credential.chmod(0o600)

    def launch(self, script, **env):
        log = self.tmp / 'docker.json'
        log.unlink(missing_ok=True)
        result = subprocess.run(['bash', str(self.project / 'scripts/ops' / script)], env=self.env | env, capture_output=True, text=True)
        return result, json.loads(log.read_text()) if log.exists() else None

    def refused(self, script, message, **env):
        result, container = self.launch(script, **env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertIsNone(container)


class LoadTests(LauncherCase):
    def test_the_container_gets_the_scenario_the_load_and_a_mounted_credential(self):
        result, container = self.launch('load-test.sh', K6_VUS='20', K6_DURATION='10m')
        self.assertEqual(result.returncode, 0, result.stderr)
        for argument in (f'TARGET_URL={ORIGIN}', 'K6_VUS=20', 'K6_DURATION=10m', 'SSL_CERT_FILE=/certs/ca-bundle.crt',
                         'BATTLEFIELD_K6_SERVICE_FILE=/run/battlefield-access.json', '--summary-export=/reports/k6-summary.json',
                         f'{self.credential}:/run/battlefield-access.json:ro', f'{self.scenario.parent}:/scenario:ro',
                         f'{self.project}/artifacts/performance:/reports'):
            self.assertIn(argument, container)
        self.assertEqual(container[-1], f'/scenario/{self.scenario.name}')
        self.assertNotIn(TOKEN['client_secret'], ' '.join(container) + result.stdout + result.stderr)

    def test_the_load_is_small_unless_it_is_set(self):
        _, container = self.launch('load-test.sh')
        self.assertIn('K6_VUS=3', container)
        self.assertIn('K6_DURATION=30s', container)

    def test_a_failed_load_test_fails_the_command(self):
        self.assertEqual(self.launch('load-test.sh', CONTAINER_EXIT='23')[0].returncode, 23)

    def test_a_private_certificate_authority_can_be_selected(self):
        bundle = self.tmp / 'custom ca.crt'
        bundle.write_text('test CA bundle\n')
        _, container = self.launch('load-test.sh', K6_CA_BUNDLE=str(bundle))
        self.assertIn(f'{bundle}:/certs/ca-bundle.crt:ro', container)
        bundle.write_text('')
        for path in (bundle, self.tmp / 'missing.crt'):
            self.refused('load-test.sh', 'k6 CA bundle must be a readable, nonempty file', K6_CA_BUNDLE=str(path))

    def test_it_refuses_another_environment_login_or_destination(self):
        self.refused('load-test.sh', 'set DEPLOY_ENV=production', DEPLOY_ENV='dev')
        self.refused('load-test.sh', 'requires Cloudflare authentication', AUTH_MODE='local-password')
        self.write_credential(origin='https://elsewhere.example.com')
        self.refused('load-test.sh', 'origin does not match the target')

    def test_it_names_a_missing_scenario(self):
        self.scenario.unlink()
        self.refused('load-test.sh', 'Load scenario not found')

    def test_the_application_provides_the_scenario_and_it_needs_no_other_file(self):
        scenario = APPLICATION / application_value('application_load_scenario')[0]
        imports = [line for line in scenario.read_text().splitlines() if line.startswith('import ')]
        self.assertTrue(imports)
        for line in imports:
            self.assertRegex(line, r"from 'k6(/[a-z]+)?';$")


class ScanTests(LauncherCase):
    def setUp(self):
        super().setUp()
        # The capture is tested below; here it only leaves its files.
        (self.project / 'scripts/ops/capture-scan-traffic.py').write_text(
            'import json, sys\nfrom pathlib import Path\n'
            'for name in ("plan.yaml", "coverage.json"):\n    Path(sys.argv[1], name).write_text(json.dumps(sys.argv[2:]))\n')
        self.reports = self.project / 'artifacts/security/zap'

    def test_the_scanner_has_no_network_and_no_credential(self):
        result, container = self.launch('security-scan.sh')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(container[container.index('--network') + 1], 'none')
        self.assertNotIn(str(self.credential), ' '.join(container))
        self.assertNotIn('BATTLEFIELD_ACCESS', ' '.join(container))
        self.assertEqual(container[-4:], ['zap.sh', '-cmd', '-autorun', '/capture/plan.yaml'])
        self.assertEqual(json.loads((self.reports / 'coverage.json').read_text()), application_value('application_scan_reads'))

    def test_a_failed_or_misdirected_scan_fails_and_claims_no_coverage(self):
        for env in ({'CONTAINER_EXIT': '23'}, {'SCANNED_SITE': 'https://elsewhere.example.com'}):
            with self.subTest(env=env):
                self.assertEqual(self.launch('security-scan.sh')[0].returncode, 0)
                self.assertNotEqual(self.launch('security-scan.sh', **env)[0].returncode, 0)
                self.assertFalse((self.reports / 'coverage.json').exists())

    def test_it_refuses_another_environment(self):
        self.refused('security-scan.sh', 'set DEPLOY_ENV=production', DEPLOY_ENV='dev')


class Response(io.BytesIO):
    status = 200

    def __init__(self, body, mime='application/json'):
        super().__init__(body.encode())
        self.headers = {'Content-Type': mime, 'Set-Cookie': 'secret-cookie', 'CF-Access-Jwt-Assertion': 'private-assertion'}


class CaptureTests(unittest.TestCase):
    def client(self, role='ci', content=None):
        session = {'authenticated': True, 'mode': 'cloudflare', 'capabilities': {'admin': False},
                   'actor': {'role': role, 'id': f'{ISSUER}|service:{TOKEN["client_id"]}'}}
        client = Mock()
        client.open.side_effect = [Response(json.dumps(session)), Response(json.dumps({'things': []} if content is None else content)),
                                   Response('ok', 'text/plain')]
        return client

    def test_it_records_only_the_named_reads_and_no_credential(self):
        client = self.client()
        result = capture.capture(ORIGIN, TOKEN, ISSUER, READS, client)
        self.assertEqual([entry['request']['url'] for entry in result['log']['entries']],
                         [ORIGIN + path for path in ('/v1/auth/session', '/v1/things', '/livez')])
        for call in client.open.call_args_list:
            self.assertEqual(call.args[0].get_method(), 'GET')
            self.assertEqual(call.args[0].get_header('Cf-access-client-secret'), TOKEN['client_secret'])
        for secret in (TOKEN['client_secret'], 'secret-cookie', 'private-assertion'):
            self.assertNotIn(secret, json.dumps(result))
        jobs = capture.plan(ORIGIN)['jobs']
        self.assertEqual(jobs[0]['parameters']['type'], 'har')
        self.assertNotIn('spider', [job['type'] for job in jobs])

    def test_it_stops_at_another_identity_a_login_page_or_a_reflected_credential(self):
        for client in (self.client(role='admin'), self.client(content={'login': 'Cloudflare'}),
                       self.client(content={'things': [TOKEN['client_secret']]})):
            with self.assertRaises(ValueError):
                capture.capture(ORIGIN, TOKEN, ISSUER, READS, client)

    def test_the_credential_goes_to_no_other_host(self):
        with self.assertRaises(ValueError):
            capture.capture('https://attacker.invalid', TOKEN, ISSUER, READS, self.client())

        class Redirect(urllib.request.HTTPSHandler):
            def https_open(self, request):
                response = urllib.response.addinfourl(io.BytesIO(b''), {'Location': 'https://attacker.invalid/'}, request.full_url, 302)
                response.msg = 'Found'
                return response
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}), capture.NoRedirect(), Redirect())
        with self.assertRaises(urllib.error.HTTPError):
            capture.capture(ORIGIN, TOKEN, ISSUER, READS, client)

    def test_the_command_reads_the_registered_settings_and_writes_the_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            settings = directory / 'application.env'
            settings.write_text(f'BATTLEFIELD_AUTH_MODE=cloudflare\nBATTLEFIELD_PUBLIC_ORIGIN={ORIGIN}\n'
                                f'BATTLEFIELD_ACCESS_ISSUER={ISSUER}/\nBATTLEFIELD_ACCESS_CI_CLIENT_ID={TOKEN["client_id"]}\n')
            credential = directory / 'access.json'
            credential.write_text(json.dumps(TOKEN | {'expires_at': '2999-01-01T00:00:00Z'}))
            credential.chmod(0o600)
            client = self.client()
            env = {'TARGET_URL': ORIGIN, 'BATTLEFIELD_AUTH_SECRET_FILE': str(settings),
                   'BATTLEFIELD_ACCESS_SERVICE_TOKEN_FILE': str(credential)}
            with patch.dict(os.environ, env), patch('sys.stdout', io.StringIO()), \
                    patch.object(capture.urllib.request, 'build_opener', return_value=client):
                capture.main(str(directory), '/v1/things=things')
            coverage = json.loads((directory / 'coverage.json').read_text())
            self.assertEqual(coverage['paths'], ['/v1/auth/session', '/v1/things', '/livez'])
            self.assertFalse(coverage['fullApplicationScan'])
            self.assertEqual(len(json.loads((directory / 'responses.har').read_text())['log']['entries']), 3)


if __name__ == '__main__':
    unittest.main()
