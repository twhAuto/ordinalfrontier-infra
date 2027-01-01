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

    def reaches(self, sender, name, port):
        receiver, = [pod for pod in self.pods if pod['name'] == name]
        return any(cluster.admits(policy, sender, receiver, port) for policy in self.policies)

    def test_every_address_in_a_pod_manifest_is_allowed(self):
        calls = [(pod, name, port) for pod in self.pods for name, port in pod['calls']]
        self.assertIn(('battlefield-kibana-setup', 'battlefield-elasticsearch', 9200), [(pod['name'], *call) for pod, *call in calls])
        for pod, name, port in calls:
            self.assertTrue(self.reaches(pod, name, port), f"{pod['name']} calls {name}:{port}")

    def test_monitoring_rollout_can_check_kibana(self):
        """cluster_deploy_logging_get runs inside the Elasticsearch pod and also calls Kibana."""
        library = (cluster.ROOT / 'delivery/lib/kubernetes-deployment.sh').read_text()
        self.assertIn('exec deployment/battlefield-elasticsearch ', library)
        self.assertIn('http://battlefield-kibana:5601/', library)
        elasticsearch, = [pod for pod in self.pods if pod['name'] == 'battlefield-elasticsearch']
        self.assertTrue(self.reaches(elasticsearch, 'battlefield-kibana', 5601))

    def test_prometheus_reaches_every_scraped_pod(self):
        prometheus, = self.matching(cluster.launch.PROMETHEUS['podSelector'])
        scraped = [pod for pod in self.pods if pod['scraped']]
        self.assertTrue(scraped)
        for pod in scraped:
            self.assertTrue(any(cluster.admits(policy, prometheus, pod, pod['scraped']) for policy in self.policies), pod['name'])


if __name__ == '__main__':
    unittest.main()
