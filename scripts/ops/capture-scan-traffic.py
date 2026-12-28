#!/usr/bin/env python3
"""Capture verified CI reads for an offline ZAP passive scan; never export credentials.

Usage: capture-scan-traffic.py DIRECTORY [PATH=LIST...], where LIST names the list that the JSON
answer of the application at PATH must hold. The session and the liveness answer are always read.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
from access_service import https_origin, load_credentials

SESSION, LIVENESS = '/v1/auth/session', '/livez'
SAFE_HEADERS = {'content-type', 'content-length', 'cache-control', 'pragma', 'expires',
    'content-security-policy', 'content-security-policy-report-only', 'strict-transport-security',
    'x-content-type-options', 'x-frame-options', 'referrer-policy', 'permissions-policy',
    'cross-origin-opener-policy', 'cross-origin-resource-policy', 'cross-origin-embedder-policy',
    'access-control-allow-origin', 'access-control-allow-credentials', 'server', 'date', 'vary'}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def capture(origin, credentials, issuer, reads, client=None):
    origin = https_origin(origin)
    if https_origin(credentials['origin']) != origin:
        raise ValueError('Credential destination mismatch')
    client = client or urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    entries = []
    for path in (SESSION, *reads, LIVENESS):
        headers = {'CF-Access-Client-Id': credentials['client_id'],
                   'CF-Access-Client-Secret': credentials['client_secret']}
        request = urllib.request.Request(origin + path, headers=headers)
        with client.open(request, timeout=15) as response:
            if response.status != 200:
                raise ValueError('Authenticated application content was not reached')
            body = response.read((1 << 20) + 1)
            if len(body) > 1 << 20:
                raise ValueError('Capture response exceeds the size limit')
            text = body.decode('utf-8')
            mime = response.headers.get('Content-Type', '')
            if path != LIVENESS:
                if mime.split(';')[0] != 'application/json':
                    raise ValueError('Expected an application JSON response')
                data = json.loads(text)
                if path == SESSION:
                    actor = data.get('actor', {})
                    if (data.get('authenticated') is not True or data.get('mode') != 'cloudflare'
                            or actor.get('role') != 'ci' or actor.get('id') != issuer + '|service:' + credentials['client_id']
                            or any(data.get('capabilities', {}).values())):
                        raise ValueError('Capture requires the restricted CI identity')
                elif not isinstance(data.get(reads[path]), list):
                    raise ValueError('The expected application content was not reached')
            safe_headers = [{'name': k, 'value': v} for k, v in response.headers.items() if k.lower() in SAFE_HEADERS]
            # Reject reflected credentials instead of emitting or silently sanitizing evidence.
            exported = text + json.dumps(safe_headers)
            if credentials['client_secret'] in exported or re.search(r'eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}', exported):
                raise ValueError('Response contains authentication material; refusing to export it')
            entries.append({'startedDateTime': datetime.now(timezone.utc).isoformat(), 'time': 0,
                'request': {'method': 'GET', 'url': origin + path, 'httpVersion': 'HTTP/1.1',
                    'headers': [], 'cookies': [], 'queryString': [], 'headersSize': -1, 'bodySize': 0},
                'response': {'status': 200, 'statusText': 'OK', 'httpVersion': 'HTTP/1.1',
                    'headers': safe_headers, 'cookies': [], 'content': {'size': len(body), 'mimeType': mime, 'text': text},
                    'redirectURL': '', 'headersSize': -1, 'bodySize': len(body)},
                'cache': {}, 'timings': {'send': 0, 'wait': 0, 'receive': 0}})
    return {'log': {'version': '1.2', 'creator': {'name': 'battlefield-ci', 'version': '1'}, 'entries': entries}}


def plan(origin):
    return {'env': {'contexts': [{'name': 'production-ci-read-only', 'urls': [origin]}],
            'parameters': {'failOnError': True, 'failOnWarning': True}},
        'jobs': [
            {'type': 'import', 'parameters': {'type': 'har', 'fileName': '/capture/responses.har'}},
            {'type': 'passiveScan-wait', 'parameters': {'maxDuration': 2}},
            *[{'type': 'report', 'parameters': {'template': template, 'reportDir': '/zap/wrk', 'reportFile': filename}}
              for template, filename in [('traditional-json', 'zap-report.json'), ('traditional-html', 'zap-report.html')]],
            {'type': 'exitStatus', 'parameters': {'errorLevel': 'High', 'errorExitValue': 1, 'warnExitValue': 1}}]}


def main(target, *arguments):
    os.umask(0o077)
    reads = dict(argument.split('=', 1) for argument in arguments)
    origin = https_origin(os.environ['TARGET_URL'])
    helper = Path(__file__).resolve().parents[1] / 'lib/application-env.cjs'
    result = subprocess.run(['node', str(helper), 'json', os.environ['BATTLEFIELD_AUTH_SECRET_FILE']], capture_output=True, check=True)
    app = json.loads(result.stdout)
    if app.get('BATTLEFIELD_AUTH_MODE') != 'cloudflare' or https_origin(app.get('BATTLEFIELD_PUBLIC_ORIGIN')) != origin:
        raise ValueError('Capture target must match the production Access application')
    credentials = load_credentials(os.environ['BATTLEFIELD_ACCESS_SERVICE_TOKEN_FILE'], origin, app.get('BATTLEFIELD_ACCESS_CI_CLIENT_ID', ''))
    har = capture(origin, credentials, app['BATTLEFIELD_ACCESS_ISSUER'].rstrip('/'), reads)
    directory = Path(target)
    (directory / 'responses.har').write_text(json.dumps(har))
    (directory / 'plan.yaml').write_text(json.dumps(plan(origin)))
    paths = [entry['request']['url'].removeprefix(origin) for entry in har['log']['entries']]
    (directory / 'coverage.json').write_text(json.dumps({'mode': 'authenticated-passive-capture', 'paths': paths,
        'credentialsExported': False, 'fullApplicationScan': False}) + '\n')
    print(f'Verified authenticated response capture: {", ".join(paths)}. Credentials excluded.')


if __name__ == '__main__':
    try:
        main(*sys.argv[1:])
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError):
        raise SystemExit('Authenticated ZAP capture failed; check Access, CI identity and application responses. No credentials or response bodies are logged.')
