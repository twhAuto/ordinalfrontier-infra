#!/usr/bin/env python3
"""Render a fail-closed Tunnel deployment and application auth config; never call Cloudflare."""
import argparse
import json
import hashlib
from pathlib import Path
import re


def valid_hostname(hostname):
    return bool(re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', hostname or '')) and '.' in hostname


def hostname_routes(hostname, team, audience):
    """Route one Access-protected hostname to the API and the frontend."""
    access = {'access': {'required': True, 'teamName': team, 'audTag': [audience]}}
    return [{'hostname': hostname, 'path': '^/v1/.*', 'service': 'http://battlefield-api:8080', 'originRequest': access},
            {'hostname': hostname, 'service': 'http://battlefield-frontend:8080', 'originRequest': access}]


def guest_routes(args):
    """Route the optional guest hostname, validated by the guest Access application's audience."""
    hostname, audience = getattr(args, 'guest_hostname', '') or '', getattr(args, 'guest_audience', '') or ''
    if not hostname and not audience:
        return []
    if not valid_hostname(hostname) or hostname == args.hostname or not re.fullmatch(r'[a-fA-F0-9]{64}', audience) or audience == args.audience:
        raise ValueError('guest hostname and audience must be set together and differ from the application')
    return hostname_routes(hostname, args.team, audience)


def render(args):
    if not valid_hostname(args.hostname):
        raise ValueError('invalid application hostname')
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', args.team):
        raise ValueError('invalid Access team name')
    if not re.fullmatch(r'[a-fA-F0-9]{64}', args.audience):
        raise ValueError('Access application audience must be its 64-character AUD tag')
    if not re.fullmatch(r'[a-f0-9-]{36}', args.tunnel_id):
        raise ValueError('invalid tunnel UUID')
    if not re.fullmatch(r'cloudflare/cloudflared@sha256:[a-f0-9]{64}', args.cloudflared_image):
        raise ValueError('provide a verified, digest-pinned cloudflared image')
    ingress = hostname_routes(args.hostname, args.team, args.audience) + guest_routes(args) + [{'service': 'http_status:404'}]
    config = {'tunnel': args.tunnel_id, 'credentials-file': '/etc/tunnel/credentials.json',
              'metrics': '0.0.0.0:2000', 'no-autoupdate': True, 'ingress': ingress}
    cm = {'apiVersion': 'v1', 'kind': 'ConfigMap', 'metadata': {'name': 'battlefield-tunnel'}, 'data': {'config.yml': json.dumps(config)}}
    deployment = {'apiVersion': 'apps/v1', 'kind': 'Deployment', 'metadata': {'name': 'battlefield-tunnel'}, 'spec': {
        'replicas': 2, 'selector': {'matchLabels': {'app': 'battlefield-tunnel'}},
        'template': {'metadata': {'labels': {'app': 'battlefield-tunnel', 'app.kubernetes.io/component': 'tunnel'}, 'annotations': {
            'prometheus.io/scrape': 'true', 'prometheus.io/port': '2000', 'prometheus.io/path': '/metrics',
            'checksum/config': hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
            'checksum/credentials': getattr(args, 'credential_checksum', '')}}, 'spec': {
            'automountServiceAccountToken': False,
            'securityContext': {'runAsNonRoot': True, 'runAsUser': 65532, 'runAsGroup': 65532, 'fsGroup': 65532, 'seccompProfile': {'type': 'RuntimeDefault'}},
            'containers': [{'name': 'cloudflared', 'image': args.cloudflared_image,
                'args': ['tunnel', '--config', '/etc/cloudflared/config.yml', 'run'],
                'securityContext': {'allowPrivilegeEscalation': False, 'readOnlyRootFilesystem': True, 'capabilities': {'drop': ['ALL']}},
                'resources': {'requests': {'cpu': '100m', 'memory': '128Mi'}, 'limits': {'cpu': '500m', 'memory': '256Mi'}},
                'ports': [{'name': 'metrics', 'containerPort': 2000}],
                'readinessProbe': {'httpGet': {'path': '/ready', 'port': 2000}},
                'volumeMounts': [{'name': 'config', 'mountPath': '/etc/cloudflared', 'readOnly': True}, {'name': 'credentials', 'mountPath': '/etc/tunnel', 'readOnly': True}]}],
            'volumes': [{'name': 'config', 'configMap': {'name': 'battlefield-tunnel'}},
                        {'name': 'credentials', 'secret': {'secretName': 'battlefield-tunnel', 'defaultMode': 288}}]}}}}
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'tunnel.json').write_text(json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': [cm, deployment]}, indent=2) + '\n')
    (out / 'tunnel.json').chmod(0o600)
    write_policies(out)
    # No password, signing key, tunnel credentials, or CLI credentials belong in these files.
    return config


def pods(name, component, part_of=None):
    labels = {'app.kubernetes.io/name': name, 'app.kubernetes.io/component': component}
    if part_of:
        labels['app.kubernetes.io/part-of'] = part_of
    return {'podSelector': {'matchLabels': labels}}


def application(component):
    return pods('autonomous-battlefield', component)


def monitoring(name, component='observability'):
    return pods(name, component, 'autonomous-battlefield')


def in_namespace(namespace, peer):
    return {'namespaceSelector': {'matchLabels': {'kubernetes.io/metadata.name': namespace}}, **peer}


TUNNEL = {'podSelector': {'matchLabels': {'app': 'battlefield-tunnel'}}}
GATEWAY = in_namespace('envoy-gateway-system', {'podSelector': {'matchLabels': {
    'gateway.envoyproxy.io/owning-gateway-namespace': 'battlefield',
    'gateway.envoyproxy.io/owning-gateway-name': 'battlefield-local'}}})
PROMETHEUS = monitoring('prometheus')
SERVICES = [application(component) for component in ('api', 'engine', 'ai-gateway', 'agent')]

# Every connection that a pod in the namespace accepts from another pod: the policy, the
# receiving pods, and for each port the sending pods. The AI gateway's rule is in the
# application's own manifests.
ALLOWED = (
    ('battlefield-api-tunnel-only', application('api'), {8080: [TUNNEL, application('frontend'), PROMETHEUS]}),
    ('battlefield-frontend-tunnel-only', application('frontend'), {8080: [TUNNEL]}),
    ('battlefield-engine-ingress', application('engine'), {8081: [PROMETHEUS]}),
    ('battlefield-tunnel-ingress', TUNNEL, {2000: [PROMETHEUS]}),
    ('battlefield-database-ingress', application('database'),
     {5432: [application(component) for component in ('api', 'engine', 'ai-gateway', 'migration')]}),
    ('battlefield-otel-collector-ingress', monitoring('otel-collector'), {4317: SERVICES, 4318: SERVICES}),
    ('battlefield-tempo-ingress', monitoring('tempo'),
     {3200: [monitoring('grafana')], 4317: [monitoring('otel-collector')]}),
    ('battlefield-prometheus-ingress', PROMETHEUS, {9090: [monitoring('grafana')]}),
    ('battlefield-kube-state-metrics-ingress', monitoring('kube-state-metrics'), {8080: [PROMETHEUS]}),
    ('battlefield-elasticsearch-ingress', monitoring('elasticsearch', 'logging'),
     {9200: [in_namespace('battlefield-logging', monitoring('fluent-bit', 'logging')),
             monitoring('kibana', 'logging'), monitoring('kibana-setup', 'logging')]}),
    # A monitoring rollout checks Kibana's saved objects from inside the Elasticsearch pod.
    ('battlefield-kibana-ingress', monitoring('kibana', 'logging'),
     {5601: [GATEWAY, monitoring('kibana-setup', 'logging'), monitoring('elasticsearch', 'logging')]}),
    ('battlefield-grafana-ingress', monitoring('grafana'), {3000: [GATEWAY]}),
)


def network_policies():
    def policy(name, receivers, ingress):
        return {'apiVersion': 'networking.k8s.io/v1', 'kind': 'NetworkPolicy', 'metadata': {'name': name},
                'spec': {**receivers, 'policyTypes': ['Ingress'], 'ingress': ingress}}

    allowed = [policy(name, receivers, [{'from': senders, 'ports': [{'protocol': 'TCP', 'port': port}]}
                                        for port, senders in ports.items()])
               for name, receivers, ports in ALLOWED]
    # kubectl applies a list in order, so every allowed connection is in place before the rest is denied.
    return allowed + [policy('battlefield-default-deny', {'podSelector': {}}, [])]


def write_policies(out):
    out.mkdir(parents=True, exist_ok=True)
    path = out / 'network-policies.json'
    path.write_text(json.dumps({'apiVersion': 'v1', 'kind': 'List', 'items': network_policies()}, indent=2) + '\n')
    path.chmod(0o600)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    parser.add_argument('--policies-only', action='store_true')
    for name in ('hostname', 'team', 'audience', 'tunnel-id', 'cloudflared-image', 'guest-hostname', 'guest-audience'):
        parser.add_argument('--' + name)
    try:
        args = parser.parse_args()
        if args.policies_only:
            write_policies(Path(args.output))
        else:
            if not all(getattr(args, name) for name in ('hostname', 'team', 'audience', 'tunnel_id', 'cloudflared_image')):
                parser.error('Full tunnel rendering requires hostname, team, audience, tunnel-id and cloudflared-image')
            render(args)
    except ValueError as e:
        parser.error(str(e))
