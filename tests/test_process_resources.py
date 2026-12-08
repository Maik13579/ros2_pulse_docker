from copy import deepcopy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from pulse_docker.cli import parser, view
from pulse_docker.collect import collect
from pulse_docker.reader import process_info, read_directory
from pulse_web.store import SnapshotStore
from test_collect import FakeDocker
from test_web import snapshot


class ProcessStatTests(unittest.TestCase):
    def test_existing_stat_read_provides_cpu_rss_threads_state_and_uptime(self):
        fields = ['S'] + ['0'] * 21
        for index, value in ((11, 150), (12, 50), (13, 99999), (14, 99999), (17, 8), (19, 1000), (21, 256)):
            fields[index] = str(value)
        text = '7 (node (worker)) ' + ' '.join(fields)
        with patch('pulse_docker.reader.Path.read_text', side_effect=[text, '123.45 0']), \
             patch('pulse_docker.reader.os.sysconf', side_effect=lambda name: {'SC_CLK_TCK':100, 'SC_PAGE_SIZE':4096}[name]), \
             patch('pulse_docker.reader.time.monotonic', return_value=50):
            info = process_info(7)
        self.assertEqual(info['comm'], 'node (worker)')
        self.assertAlmostEqual(info['process_age_s'], 113.45)
        self.assertEqual(info['resources'], {'state':'S', 'threads':8, 'memory_bytes':1048576,
                                           'cpu_seconds':2, 'sampled_at_s':50, 'cpu_percent':None})

    def test_reused_pid_does_not_attach_current_resources_to_an_old_log(self):
        with tempfile.TemporaryDirectory() as directory:
            record = {'ts_ns':str(time.time_ns()-3_000_000_000), 'window_s':5, 'nodes':['/old'], 'endpoints':[]}
            Path(directory, 'topic_freq.7.log').write_text(json.dumps(record)+'\n')
            info = {'start_ticks':200, 'comm':'new', 'running':True, 'process_age_s':.1,
                    'resources':{'cpu_seconds':1, 'sampled_at_s':10, 'state':'R', 'threads':1, 'memory_bytes':4096}}
            with patch('pulse_docker.reader.process_info', return_value=info):
                process = read_directory(directory)['processes'][0]
            self.assertEqual(process['status'], 'starting')
            self.assertNotIn('resources', process)


class MetricDocker(FakeDocker):
    started_at = 'first-start'
    ticks = 100
    total = 10
    sampled = 20
    stamp = '1000000000'
    exec_calls = 0

    def containers(self):
        return super().containers()[:1]

    def inspect(self, cid):
        result = super().inspect(cid)
        result['State']['StartedAt'] = self.started_at
        return result

    def exec(self, cid, command):
        self.exec_calls += 1
        known = json.loads(command[-1])
        assert all('_cpu' not in entry for entry in known.values()), 'CPU baselines must not enlarge the reader argv'
        data = json.loads(super().exec(cid, command))
        process = data['processes'][0]
        process.update(start_ticks=self.ticks, language='cpp', process_age_s=30,
                       resources={'cpu_seconds':self.total, 'sampled_at_s':self.sampled,
                                  'state':'S', 'threads':8, 'memory_bytes':1048576})
        process['window']['ts_ns'] = self.stamp
        data['process_cache'] = {'7':{'start_ticks':self.ticks, 'comm':'node', 'nodes_hash':'nodes',
                                    'ts_ns':self.stamp, 'language':'cpp'}}
        return json.dumps(data)


class CollectionMetricTests(unittest.TestCase):
    def setUp(self):
        self.client, self.cache = MetricDocker(), {}

    def collect(self):
        return collect(self.client, 'host', workers=1, process_cache=self.cache)['containers'][0]['processes'][0]

    def test_cpu_uses_interval_samples_not_process_lifetime_or_pulse_windows(self):
        self.assertIsNone(self.collect()['resources']['cpu_percent'])
        self.client.total, self.client.sampled = 15, 22
        process = self.collect()
        self.assertEqual(process['resources'], {'cpu_percent':250, 'memory_bytes':1048576, 'threads':8, 'state':'S'})
        self.assertEqual(process['window']['ts_ns'], self.client.stamp, 'unchanged Pulse windows do not suppress OS samples')
        self.assertNotIn('_cpu', process)
        self.assertEqual(self.client.exec_calls, 2, 'resource metrics add no Docker exec calls')
        self.client.total, self.client.sampled = 15, 27
        self.assertEqual(self.collect()['resources']['cpu_percent'], 0)

    def test_restarts_and_counter_or_clock_resets_do_not_reuse_invalid_baselines(self):
        self.collect()
        for field, value in (('ticks', 200), ('started_at', 'new-start'), ('total', 0), ('sampled', 1)):
            self.client.total += 5
            self.client.sampled += 2
            setattr(self.client, field, value)
            with self.subTest(field=field):
                self.assertIsNone(self.collect()['resources']['cpu_percent'])

    def test_cli_process_view_exposes_metrics_and_accepts_older_agents(self):
        process = self.collect()
        data = snapshot()
        data['containers'][0]['processes'] = [process]
        row = view(data, parser().parse_args(['processes']))[0]
        self.assertEqual((row['memory_mib'], row['threads'], row['process_state'], row['uptime_s']), (1, 8, 'S', 30))
        process['resources'] = None
        self.assertIsNone(view(data, parser().parse_args(['processes']))[0]['memory_mib'])


class ServerMetricTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.store = SnapshotStore(clock=lambda:self.now)
        self.data = snapshot()
        self.process = self.data['containers'][0]['processes'][0]
        self.process.update(process_age_s=30, running=True,
                            resources={'cpu_percent':250, 'memory_bytes':1048576, 'threads':8, 'state':'S'})

    def test_uptime_advances_without_turning_pulse_age_into_process_age(self):
        self.process.update(status='stale', age_s=30)
        self.store.put(self.data)
        self.now = 5
        process = self.store.state()['hosts'][0]['snapshot']['containers'][0]['processes'][0]
        self.assertEqual(process['process_age_s'], 35)
        self.assertEqual((process['status'], process['resources']['cpu_percent']), ('stale',250))
        self.assertEqual(self.process['process_age_s'], 30, 'source snapshot is not mutated')
        self.now = 20
        process = self.store.state()['hosts'][0]['snapshot']['containers'][0]['processes'][0]
        self.assertEqual(process['process_age_s'], 30, 'offline hosts cannot report a progressing uptime')

    def test_zombie_state_and_stopped_uptime_are_distinct_from_pulse_freshness(self):
        self.process.update(running=False, status='exited')
        self.process['resources']['state'] = 'Z'
        self.store.put(self.data)
        self.now = 5
        process = self.store.state()['hosts'][0]['snapshot']['containers'][0]['processes'][0]
        self.assertEqual((process['process_age_s'], process['resources']['state']), (30,'Z'))

    def test_invalid_metrics_are_rejected_without_affecting_legacy_snapshots(self):
        self.assertTrue(self.store.put(snapshot()))
        for field, value in (('cpu_percent',float('nan')), ('cpu_percent',-1), ('threads',True), ('memory_bytes',-1), ('state','Sleeping')):
            data = deepcopy(self.data)
            data['sequence'] = 2
            data['containers'][0]['processes'][0]['resources'][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.store.put(data)
