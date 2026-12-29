#!/usr/bin/env python3
"""Offline evidence tests for the isolated two-release K3s recovery rehearsal."""
import copy
import importlib.util
import json
import re
import tempfile
import subprocess
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('delivery_rehearsal', ROOT/'delivery/scripts/rehearse-k3s-delivery.py')
rehearsal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rehearsal)
OLD = {'backend': 'ghcr.io/test/backend@sha256:'+'a'*64,
       'frontend': 'ghcr.io/test/frontend@sha256:'+'b'*64, 'revision': 'c'*40,
       'backend_revision': 'c'*40, 'frontend_revision': '1'*40, 'migration': 2}
NEW = {'backend': 'ghcr.io/test/backend@sha256:'+'d'*64,
       'frontend': 'ghcr.io/test/frontend@sha256:'+'e'*64, 'revision': 'f'*40,
       'backend_revision': 'f'*40, 'frontend_revision': '2'*40, 'migration': 2}


PODS = {'items': [{'metadata': {'name': name, 'namespace': 'battlefield', 'uid': 'uid-'+name}, 'status': {'phase': 'Running'}}
                  for name in ('battlefield-postgres-0', 'prometheus-1', 'battlefield-api-1')]}


def state(release):
    return {'deployments': {'items': [
        {'metadata': {'name': name, 'generation': 2},
         'spec': {'replicas': 1, 'template': {'spec': {'containers': [{
             'name': name.removeprefix('battlefield-'),
             'image': release['frontend' if name == 'battlefield-frontend' else 'backend']}]}}},
         'status': {'observedGeneration': 2, 'updatedReplicas': 1, 'readyReplicas': 1, 'availableReplicas': 1}}
        for name in (*rehearsal.recovery.BACKENDS, 'battlefield-frontend')]},
        'claims': {'items': [{'metadata': {'name': name, 'uid': 'uid-'+name},
            'spec': {'volumeName': 'pv-'+name, 'storageClassName': 'battlefield-retained'},
            'status': {'phase': 'Bound'}} for name in ('data-battlefield-postgres-0', 'battlefield-elasticsearch-data')]},
        'pods': copy.deepcopy(PODS), 'migrations': [0, 1, 2]}


class Cluster:
    """Answers full checkpoints from a list, and partial reads from what the commands did so far."""
    def __init__(self, snapshots):
        self.snapshots, self.current = iter(snapshots), None

    def __call__(self, *names):
        if not names:
            self.current = next(self.snapshots)
        return {name: self.current[name] for name in names or self.current}


class RehearsalTests(unittest.TestCase):
    def read(self, previous, current):
        """What the rehearsal makes of two signed release files."""
        files = {'old': previous, 'new': current}
        def signed(reference, key):
            self.assertEqual(key, 'cosign.pub')
            release = files[reference]
            return {'revision': release['revision'], 'latestMigration': release['migration'], 'images': {
                name: {'reference': release[name], 'revision': release[name + '_revision']} for name in ('backend', 'frontend')}}
        with patch.object(rehearsal.release_check, 'pinned_release', side_effect=signed):
            return rehearsal.releases('old', 'new', 'cosign.pub')

    def test_releases_come_from_their_signed_files_and_must_allow_going_back(self):
        self.assertEqual(self.read(OLD, NEW), (OLD, NEW))
        # A release may repeat one image of the release before it.
        repeated = NEW | {name: OLD[name] for name in ('frontend', 'frontend_revision')}
        self.assertEqual(self.read(OLD, repeated), (OLD, repeated))
        for change, reason in (({'revision': OLD['revision']}, 'different revisions'),
                               ({'backend': OLD['backend'], 'frontend': OLD['frontend']}, 'different revisions'),
                               ({'migration': 3}, 'same newest migration')):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, reason):
                self.read(OLD, NEW | change)

    def test_evidence_rejects_wrong_images_and_unfinished_rollouts(self):
        for change in ('wrong image', 'stale generation', 'old replicas', 'unready', 'unavailable', 'scaled down'):
            sample = state(OLD)
            item = sample['deployments']['items'][1]
            if change == 'wrong image':
                item['spec']['template']['spec']['containers'][0]['image'] = NEW['backend']
            elif change == 'stale generation': item['status']['observedGeneration'] = 1
            elif change == 'old replicas': item['status']['updatedReplicas'] = 0
            elif change == 'unready': item['status']['readyReplicas'] = 0
            elif change == 'unavailable': item['status']['availableReplicas'] = 0
            else: item['spec']['replicas'] = 0
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'converge'):
                rehearsal.checkpoint(sample, OLD)

    def test_hpa_convergence_retries_but_remains_bounded_and_strict(self):
        pending = state(OLD)
        pending['deployments']['items'][0]['spec']['replicas'] = 2
        ready = copy.deepcopy(pending)
        ready['deployments']['items'][0]['status'].update(updatedReplicas=2, readyReplicas=2, availableReplicas=2)
        with patch.object(rehearsal.time, 'sleep') as sleep:
            inspect = Mock(side_effect=[pending, ready])
            self.assertEqual(rehearsal.converged_checkpoint(inspect, OLD)['revision'], OLD['revision'])
            self.assertEqual(inspect.call_count, 2)
            sleep.assert_called_once_with(5)
        with patch.object(rehearsal.time, 'sleep') as sleep:
            inspect = Mock(return_value=pending)
            with self.assertRaises(rehearsal.RolloutPending):
                rehearsal.converged_checkpoint(inspect, OLD)
            self.assertEqual(inspect.call_count, 7)
            self.assertEqual(sleep.call_count, 6)
        inspect = Mock(return_value=state(NEW))
        with self.assertRaises(ValueError):
            rehearsal.converged_checkpoint(inspect, OLD)
        self.assertEqual(inspect.call_count, 1)

    def test_inspection_uses_recovery_ledger_contract_and_private_failure_log(self):
        snapshot = state(OLD)
        outputs = [SimpleNamespace(stdout=json.dumps(snapshot[k])) for k in ('deployments', 'claims', 'pods', 'migrations')]
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary)
            with patch.object(rehearsal.subprocess, 'run', side_effect=outputs) as run:
                self.assertEqual(rehearsal.inspect_delivery({}, evidence), snapshot)
            calls = run.call_args_list
            self.assertEqual(len(calls), 4)
            with patch.object(rehearsal.subprocess, 'run', side_effect=outputs[:1]) as run:
                self.assertEqual(rehearsal.inspect_delivery({}, evidence, 'deployments'), {'deployments': snapshot['deployments']})
            query = calls[-1].args[0][-1]
            recovery_script = (ROOT/'delivery/scripts/production-recovery.sh').read_text()
            recovery_query = re.search(r'"(SELECT COALESCE[^\n]+;)"', recovery_script).group(1)
            self.assertEqual(query, recovery_query)
            self.assertIn('battlefield-postgres-0', calls[-1].args[0])
            for call in calls:
                self.assertIn('--request-timeout=15s', call.args[0])
                self.assertEqual(call.kwargs['timeout'], 30)
            for failure in (subprocess.CalledProcessError(1, ['kubectl'], output='private failure'),
                            subprocess.TimeoutExpired(['kubectl'], 30, output=b'private timeout')):
                with patch.object(rehearsal.subprocess, 'run', side_effect=failure):
                    with self.assertRaisesRegex(ValueError, 'inspect inspection.private.log') as raised:
                        rehearsal.inspect_delivery({}, evidence)
                self.assertNotIn('private failure', str(raised.exception))
                self.assertIn(type(failure).__name__, (evidence/'inspection.private.log').read_text())
            self.assertIn('private failure', (evidence/'inspection.private.log').read_text())
            self.assertIn('private timeout', (evidence/'inspection.private.log').read_text())

    def test_evidence_rejects_missing_unbound_or_wrong_storage(self):
        for change in ('missing', 'unbound', 'wrong class', 'missing volume'):
            sample = state(OLD)
            if change == 'missing': sample['claims']['items'].pop()
            elif change == 'unbound': sample['claims']['items'][0]['status']['phase'] = 'Pending'
            elif change == 'wrong class': sample['claims']['items'][0]['spec']['storageClassName'] = 'local-path'
            else: sample['claims']['items'][0]['spec']['volumeName'] = ''
            with self.subTest(change=change), self.assertRaises(ValueError):
                rehearsal.checkpoint(sample, OLD)
        for ledger in ([], None, [2, 1], [0, 1, 1]):
            with self.subTest(ledger=ledger), self.assertRaises(ValueError):
                rehearsal.checkpoint(state(OLD) | {'migrations': ledger}, OLD)

    def execute(self, snapshots, current=NEW, command=None, probe=None):
        report = {'passed': False}
        command = command or Mock()
        probe = probe or Mock()
        self.selected = Mock()
        rehearsal.exercise_delivery(command, self.selected, Cluster(snapshots), probe, OLD, current, report)
        return report, command, probe

    def test_two_release_run_proves_upgrade_and_restoration_without_replacing_record(self):
        report, command, probe = self.execute([state(OLD), state(OLD), state(NEW), state(OLD)])
        self.assertTrue(report['database_bound_rollback'])
        self.assertFalse(report['passed'])  # Guest cleanup must succeed before overall acceptance.
        self.assertFalse(report['authenticated_public_smoke'])
        self.assertEqual(report['checkpoints']['current']['images']['battlefield-api'], NEW['backend'])
        self.assertEqual(report['checkpoints']['restored']['images']['battlefield-api'], OLD['backend'])
        self.assertEqual(probe.call_count, 4)
        records = [c for c in command.call_args_list if c.args[0].endswith('production-recovery.sh')]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].args[-1], OLD['revision'])
        deploys = [c for c in command.call_args_list if c.args[0].endswith('with-ghcr-auth.sh')]
        # Each image is checked against the commit that it was built from, which may be older than the release.
        for deploy, release in zip(deploys, (OLD, OLD, NEW, NEW), strict=True):
            self.assertEqual(deploy.args[-1], release['revision'])
            self.assertEqual(deploy.kwargs['BACKEND_IMAGE_REVISION'], release['backend_revision'])
            self.assertEqual(deploy.kwargs['FRONTEND_IMAGE_REVISION'], release['frontend_revision'])
        self.assertEqual((deploys[1].kwargs['BACKEND_IMAGE_REF'], deploys[1].kwargs['FRONTEND_IMAGE_REF']), ('', ''))
        self.assertEqual(command.call_args_list[-1].args, ('delivery/scripts/rollback.sh', OLD['backend'], OLD['frontend']))
        # Each release is delivered with its own files.
        self.assertEqual([c.args[0] for c in self.selected.call_args_list], [OLD['revision']] * 2 + [NEW['revision']] * 2)

    def test_interrupted_release_is_delivered_again_with_the_same_images(self):
        report, command, _ = self.execute([state(OLD), state(OLD), state(NEW), state(OLD)])
        deploys = [c for c in command.call_args_list if c.args[0].endswith('with-ghcr-auth.sh')]
        interrupted, repeated = deploys[-2:]
        self.assertTrue(callable(interrupted.kwargs['interrupt']))
        self.assertEqual(interrupted.kwargs['ROLLBACK_ON_FAILURE'], '1')
        self.assertNotIn('interrupt', repeated.kwargs)
        self.assertEqual(interrupted.kwargs['BACKEND_IMAGE_REF'], repeated.kwargs['BACKEND_IMAGE_REF'])
        self.assertEqual(report['interrupted_release_left']['battlefield-api'], OLD['backend'])

    def test_interruption_waits_until_an_image_of_the_new_release_is_selected(self):
        for changed in ('backend', 'frontend'):
            current = OLD | {changed: NEW[changed], 'revision': NEW['revision']}
            cluster = Cluster([state(OLD), state(OLD), state(current), state(OLD)])
            seen = []
            def command(name, *arguments, interrupt=None, **options):
                if interrupt:
                    seen.append(interrupt())
                    saved, cluster.current = cluster.current, state(current)
                    seen.append(interrupt())
                    cluster.current = saved
            with self.subTest(changed=changed):
                rehearsal.exercise_delivery(command, Mock(), cluster, Mock(), OLD, current, {})
                self.assertEqual(seen, [False, True])

    def test_waiting_to_interrupt_fails_when_the_command_ends_or_never_gets_there(self):
        running, ended = SimpleNamespace(poll=lambda: None), SimpleNamespace(poll=lambda: 0)
        with patch.object(rehearsal.time, 'sleep'):
            rehearsal.wait_to_interrupt(running, Mock(side_effect=[False, False, True]))
            with self.assertRaisesRegex(ValueError, 'ended before'):
                rehearsal.wait_to_interrupt(ended, Mock(return_value=False))
            with self.assertRaisesRegex(ValueError, 'did not reach'):
                rehearsal.wait_to_interrupt(running, Mock(return_value=False), limit=-1)

    def test_repeated_monitoring_rollout_must_keep_every_lasting_pod(self):
        first = state(OLD)
        job = {'metadata': {'name': 'backup-1', 'namespace': 'battlefield', 'uid': '1', 'ownerReferences': [{'kind': 'Job'}]},
               'status': {'phase': 'Running'}}
        first['pods']['items'].append(job)
        self.assertEqual(set(rehearsal.supporting_pods(first)), {'battlefield-postgres-0', 'prometheus-1'})
        cluster = Cluster([first])
        rollouts = []
        def command(name, *arguments, **options):
            if name.endswith('observability.sh'):
                rollouts.append(name)
                if len(rollouts) == 2:
                    cluster.current['pods']['items'][1]['metadata']['uid'] = 'replacement'
        report = {}
        with self.assertRaisesRegex(ValueError, 'replaced a running pod'):
            rehearsal.exercise_delivery(command, Mock(), cluster, Mock(), OLD, NEW, report)
        self.assertEqual(report['checkpoint_failure'], 'monitoring_replaced')

    def test_changed_migrations_or_replaced_claims_stop_before_rollback(self):
        for change in ('migration', 'claim'):
            upgraded = state(NEW)
            if change == 'migration': upgraded['migrations'].append(3)
            else: upgraded['claims']['items'][0]['metadata']['uid'] = 'replacement'
            command = Mock()
            report = {}
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'current: migration ledger changed' if change == 'migration' else 'current: retained claim identities changed'):
                rehearsal.exercise_delivery(command, Mock(), Cluster([state(OLD), state(OLD), upgraded]),
                                            Mock(), OLD, NEW, report)
            self.assertEqual(report['checkpoint_failure'],
                             'migration_ledger_changed' if change == 'migration' else 'retained_claims_changed')
            self.assertEqual(report['stage'], 'current')
            self.assertFalse(any(c.args[0].endswith('rollback.sh') for c in command.call_args_list))

    def test_noop_rollback_or_failed_probe_cannot_produce_passing_evidence(self):
        with self.assertRaisesRegex(ValueError, 'converge'):
            self.execute([state(OLD), state(OLD), state(NEW), state(NEW)])
        command = Mock()
        with self.assertRaisesRegex(ValueError, 'readiness failed'):
            self.execute([state(OLD)], command=command, probe=Mock(side_effect=ValueError('readiness failed')))
        self.assertEqual([Path(c.args[0]).name for c in command.call_args_list], ['with-ghcr-auth.sh', 'observability.sh'])


if __name__ == '__main__':
    unittest.main()
