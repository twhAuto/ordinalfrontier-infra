#!/usr/bin/env python3
"""Check that the network policies name real pods and ports, and forget no connection.

A policy with a wrong label denies a connection without any error. Requires PyYAML.
"""
import sys
sys.dont_write_bytecode = True
import unittest

import cluster_workloads as cluster


# Only the node probes this port, and policies do not apply to the node.
PROBED_ONLY = {('battlefield-otel-collector', 13133)}

# Connections that the manifest of the sending pod does not show, because the address comes from
# a setting, a Secret or a separate configuration file.
CONFIGURED_ELSEWHERE = {
    'battlefield-migrate': [('battlefield-postgres', 5432)],
    'battlefield-api': [('battlefield-postgres', 5432), ('battlefield-otel-collector', 4318)],
    'battlefield-engine': [('battlefield-postgres', 5432), ('battlefield-otel-collector', 4318)],
    'battlefield-ai-gateway': [('battlefield-postgres', 5432), ('battlefield-otel-collector', 4318)],
    'battlefield-agent': [('battlefield-ai-gateway', 8084), ('battlefield-otel-collector', 4318)],
    'battlefield-frontend': [('battlefield-api', 8080)],
    'battlefield-tunnel': [('battlefield-api', 8080), ('battlefield-frontend', 8080)],
    'battlefield-fluent-bit': [('battlefield-elasticsearch', 9200)],
    'battlefield-grafana': [('battlefield-prometheus', 9090), ('battlefield-tempo', 3200)],
    'battlefield-otel-collector': [('battlefield-tempo', 4317)],
    # cluster_deploy_logging_get runs inside the Elasticsearch pod and also calls Kibana.
    'battlefield-elasticsearch': [('battlefield-kibana', 5601)],
}


class NetworkPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.documents = cluster.documents()
        cls.pods = cluster.workloads(cls.documents)
        cls.delivered = cluster.launch.network_policies()
        cls.policies = cls.delivered + cluster.resources('NetworkPolicy', cls.documents)

    def matching(self, selector, namespace=cluster.NAMESPACE):
        return [pod for pod in self.pods if pod['namespace'] == namespace and cluster.selects(selector, pod['labels'])]

    def test_everything_not_listed_is_denied(self):
        last = self.delivered[-1]
        self.assertEqual(last['spec'], {'podSelector': {}, 'policyTypes': ['Ingress'], 'ingress': []})
        self.assertEqual([policy for policy in self.delivered[:-1] if not policy['spec']['podSelector'].get('matchLabels')], [])
        # An empty list of peers or ports would admit everyone, or every port.
        for policy in self.policies:
            for rule in policy['spec']['ingress']:
                self.assertTrue(rule['from'] and rule['ports'], policy['metadata']['name'])
                self.assertTrue(all(peer.get('podSelector', {}).get('matchLabels') for peer in rule['from']), policy['metadata']['name'])

    def test_every_rule_names_a_pod_that_exists_and_a_port_that_it_opens(self):
        for policy in self.policies:
            name, spec = policy['metadata']['name'], policy['spec']
            receivers = self.matching(spec['podSelector'])
            self.assertTrue(receivers, name)
            for rule in spec['ingress']:
                for port in rule['ports']:
                    for receiver in receivers:
                        self.assertIn(port['port'], receiver['ports'].values(), f"{name}: {receiver['name']}")
                for peer in rule['from']:
                    namespace = peer.get('namespaceSelector', {}).get('matchLabels', {}).get(
                        'kubernetes.io/metadata.name', cluster.NAMESPACE)
                    # Envoy Gateway creates its pods itself, so no manifest shows their labels.
                    if namespace != 'envoy-gateway-system':
                        self.assertTrue(self.matching(peer['podSelector'], namespace), f'{name}: {peer}')

    def test_every_service_has_a_sender(self):
        gateway = {'namespace': 'envoy-gateway-system', 'labels': cluster.launch.GATEWAY['podSelector']['matchLabels']}
        for service in cluster.resources('Service', self.documents):
            name = service['metadata']['name']
            receivers = self.matching({'matchLabels': service['spec']['selector']})
            self.assertTrue(receivers, name)
            for entry in service['spec']['ports']:
                target = entry.get('targetPort', entry['port'])
                port = receivers[0]['ports'].get(target, target)
                if (name, port) not in PROBED_ONLY:
                    self.assertTrue(any(cluster.admits(policy, sender, receivers[0], port)
                                        for policy in self.policies for sender in [*self.pods, gateway]),
                                    f'{name}:{port} has no allowed sender')

    def assert_allowed(self, sender, name, port):
        receiver, = [pod for pod in self.pods if pod['name'] == name]
        self.assertTrue(any(cluster.admits(policy, sender, receiver, port) for policy in self.policies),
                        f"{sender['name']} may not reach {name}:{port}")

    def test_every_address_in_a_pod_manifest_is_allowed(self):
        calls = [(pod, name, port) for pod in self.pods for name, port in pod['calls']]
        self.assertTrue(calls)
        for call in calls:
            self.assert_allowed(*call)

    def test_connections_that_no_pod_manifest_shows_are_allowed(self):
        for name, calls in CONFIGURED_ELSEWHERE.items():
            sender, = [pod for pod in self.pods if pod['name'] == name]
            for call in calls:
                self.assert_allowed(sender, *call)

    def test_the_migration_tries_again_in_the_same_pod(self):
        # It connects once, before K3s lets a new pod through the policies.
        job = cluster.migration()['spec']
        self.assertEqual(job['template']['spec']['restartPolicy'], 'OnFailure')
        # Restarts follow at once and then after 10, 20, 40 seconds and so on. Kubernetes deletes the
        # pod and its logs at the limit, and a delivery reads them after ROLLOUT_TIMEOUT, 300 seconds.
        self.assertGreater(10 * (2 ** (job['backoffLimit'] - 1) - 1), 300)

    def test_prometheus_reaches_every_scraped_pod(self):
        prometheus, = self.matching(cluster.launch.PROMETHEUS['podSelector'])
        scraped = [pod for pod in self.pods if pod['scraped']]
        self.assertTrue(scraped)
        for pod in scraped:
            self.assertTrue(any(cluster.admits(policy, prometheus, pod, pod['scraped']) for policy in self.policies), pod['name'])


if __name__ == '__main__':
    unittest.main()
