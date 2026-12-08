from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from pulse_docker.cli import parser, view
from pulse_docker.collect import collect, endpoints
from pulse_docker.reader import process_language, read_directory
from pulse_web.store import SnapshotStore
from test_collect import FakeDocker
from test_web import snapshot


def maps(*libraries):
    return b''.join(b'1000-2000 r-xp 00000000 00:01 1 ' + library.encode() + b'\n' for library in libraries)


class LanguageDetectionTests(unittest.TestCase):
    def test_client_library_signatures_and_mixed_processes(self):
        cases = [
            (("/usr/lib/libstdc++.so.6", "/usr/lib/libpython3.12.so"), "unknown"),
            (("/opt/ros/lib/librclcpp.so",), "cpp"),
            (("/opt/ros/lib/librclcpp.so.28.1.0",), "cpp"),
            (("/opt/ros/lib/librclcpp_lifecycle.so",), "cpp"),
            (("/opt/ros/_rclpy_pybind11.cpython-312-aarch64-linux-gnu.so",), "python"),
            (("/opt/ros/_rclpy_pybind11.so (deleted)",), "python"),
            (("/opt/ros/librclcpp.so", "/opt/ros/_rclpy_pybind11.cpython-312-x86_64-linux-gnu.so"), "mixed"),
            (("/opt/ros/not_librclcpp.so", "/tmp/prefix_rclpy_pybind11.so"), "unknown"),
        ]
        for libraries, expected in cases:
            with self.subTest(libraries=libraries), patch("pulse_docker.reader.Path.open", return_value=BytesIO(maps(*libraries))):
                self.assertEqual(process_language(123), expected)

    def test_missing_permissions_and_bounded_reads_do_not_guess(self):
        with patch("pulse_docker.reader.Path.open", side_effect=PermissionError):
            self.assertEqual(process_language(123), "unknown")
        data = maps("/opt/ros/librclcpp.so") + b'x' * 200
        with patch("pulse_docker.reader.Path.open", return_value=BytesIO(data)):
            self.assertEqual(process_language(123, limit=100), "unknown")


class LanguageCacheTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / "topic_freq.7.log"
        self.record = {"ts_ns": str(time.time_ns()), "window_s": 5, "domain_id": 42,
                       "nodes": ["/first"], "endpoints": []}
        self.info = {"start_ticks": 100, "comm": "node", "running": True, "process_age_s": 100}
        self.cache = {}
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.record) + '\n')

    def read(self):
        with patch("pulse_docker.reader.process_info", return_value=self.info):
            result = read_directory(self.root, cache=self.cache)
        self.cache = json.loads(json.dumps(result["process_cache"]))
        return result["processes"][0]

    def test_scan_once_then_refresh_when_node_membership_changes(self):
        with patch("pulse_docker.reader.process_language", side_effect=["cpp", "mixed"]) as detect:
            self.assertEqual(self.read()["language"], "cpp")
            self.record["ts_ns"] = str(time.time_ns())
            self.write()
            self.assertEqual(self.read()["language"], "cpp")
            self.assertEqual(detect.call_count, 1, "normal polls must not read maps again")
            self.record["endpoints"] = [{"node": "/python_component"}]
            self.write()
            self.assertEqual(self.read()["language"], "mixed")
            self.assertEqual(detect.call_count, 2)
            self.assertEqual(self.read()["language"], "mixed")
            self.assertEqual(detect.call_count, 2)

    def test_node_order_and_duplicate_names_do_not_trigger_refresh(self):
        self.record["nodes"] = ["/first", "/second"]
        self.write()
        with patch("pulse_docker.reader.process_language", return_value="cpp") as detect:
            self.read()
            self.record["nodes"] = ["/second", "/first", "/first"]
            self.write()
            self.read()
            self.assertEqual(detect.call_count, 1)

    def test_pid_reuse_and_executable_name_change_refresh_detection(self):
        with patch("pulse_docker.reader.process_language", side_effect=["cpp", "python", "mixed"]) as detect:
            self.read()
            self.info["start_ticks"] = 200
            self.assertEqual(self.read()["language"], "python")
            self.info["comm"] = "another-node"
            self.assertEqual(self.read()["language"], "mixed")
            self.assertEqual(detect.call_count, 3)

    def test_unknown_is_cached_until_a_node_change(self):
        with patch("pulse_docker.reader.process_language", return_value="unknown") as detect:
            self.read()
            self.read()
            self.assertEqual(detect.call_count, 1)
            self.record["nodes"].append("/second")
            self.write()
            self.read()
            self.assertEqual(detect.call_count, 2)

    def test_exited_process_keeps_only_the_last_observed_windows_result(self):
        with patch("pulse_docker.reader.process_language", return_value="python") as detect:
            self.read()
            self.info.update(start_ticks=None, comm=None, running=False)
            self.assertEqual(self.read()["language"], "python")
            self.record["ts_ns"] = str(int(self.record["ts_ns"]) + 1)
            self.write()
            self.assertEqual(self.read()["language"], "unknown")
            self.assertEqual(detect.call_count, 1)

    def test_reused_pid_with_an_old_log_is_not_classified(self):
        self.record["ts_ns"] = str(time.time_ns() - 3_000_000_000)
        self.info["process_age_s"] = .1
        self.write()
        with patch("pulse_docker.reader.process_language") as detect:
            process = self.read()
            self.assertEqual((process["status"], process["language"]), ("starting", "unknown"))
            detect.assert_not_called()
        self.assertEqual(self.cache, {})

    def test_collection_reuses_cache_and_container_restart_invalidates_it(self):
        owner = self
        class ReaderDocker(FakeDocker):
            started_at = "first-start"
            exec_calls = 0
            def containers(self):
                return super().containers()[:1]
            def inspect(self, cid):
                result = super().inspect(cid)
                result["State"]["StartedAt"] = self.started_at
                return result
            def exec(self, cid, command):
                self.exec_calls += 1
                return json.dumps(read_directory(owner.root, cache=json.loads(command[-1])))
        client, cache = ReaderDocker(), {}
        with patch("pulse_docker.reader.process_info", return_value=self.info), \
             patch("pulse_docker.reader.process_language", side_effect=["cpp", "python"]) as detect:
            first = collect(client, "host", workers=1, process_cache=cache)
            second = collect(client, "host", workers=1, process_cache=cache)
            self.assertEqual(second["containers"][0]["processes"][0]["language"], "cpp")
            self.assertNotIn("process_cache", second["containers"][0])
            self.assertEqual((client.exec_calls, detect.call_count), (2, 1))
            client.started_at = "second-start"
            third = collect(client, "host", workers=1, process_cache=cache)
            self.assertEqual(third["containers"][0]["processes"][0]["language"], "python")
            self.assertEqual((client.exec_calls, detect.call_count), (3, 2))
            self.assertNotEqual(first["containers"][0]["processes"][0]["source_id"], third["containers"][0]["processes"][0]["source_id"])
            self.assertEqual(len(cache), 1)
            self.path.unlink()
            collect(client, "host", workers=1, process_cache=cache)
            self.assertEqual(next(iter(cache.values())), {}, "removed logs must not grow the cache")


class LanguageViewsTests(unittest.TestCase):
    def test_language_flows_through_server_endpoints_and_cli_views(self):
        data = snapshot()
        data["containers"][0]["processes"][0].update(language="mixed", start_ticks=10, comm="node")
        store = SnapshotStore()
        store.put(data)
        self.assertEqual(store.state()["endpoints"][0]["language"], "mixed")
        for name in ("processes", "nodes", "endpoints"):
            self.assertEqual(view(data, parser().parse_args([name]))[0]["language"], "mixed")
        del data["containers"][0]["processes"][0]["language"]
        self.assertEqual(endpoints(data)[0]["language"], "unknown")
        invalid = deepcopy(data)
        invalid["containers"][0]["processes"][0]["language"] = "invalid"
        with self.assertRaisesRegex(ValueError, "language"):
            store.put(invalid)
