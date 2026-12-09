from copy import deepcopy
from io import StringIO
import json
import signal
import subprocess
import sys
import threading
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from unittest.mock import patch

from pulse_docker.agent import run, send_snapshot
from pulse_docker.cli import parser
from pulse_docker.docker import DockerError
from pulse_web.server import Server
from pulse_web.store import SnapshotStore


def snapshot():
    return {"schema_version": 1, "host_id": "host", "agent_session": "session-a",
            "sequence": 1, "interval_s": 5, "collected_at_ns": "1000000000",
            "containers": [{"id": "container", "name": "demo", "errors": [], "processes": [{
                "pid": 15, "source_id": "host/container/run/15/1", "status": "live", "age_s": 1,
                "window": {"ts_ns": "1000000000", "window_s": 5, "nodes": ["/node"], "domain_id": 42,
                           "endpoints": [{"topic": "/scan", "node": "/node", "side": "pub", "id": 1,
                                          "inter_hz": 20, "intra_hz": 0}]}}]}]}


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.store = SnapshotStore(clock=lambda: self.now)

    def test_duplicates_and_out_of_order_snapshots_do_not_refresh_source_age(self):
        data = snapshot()
        self.assertTrue(self.store.put(data))
        self.now = 10
        self.assertFalse(self.store.put(data))
        self.assertEqual(self.store.state()["endpoints"][0]["age_s"], 11)
        data["sequence"] = 0
        with self.assertRaises(ValueError):
            self.store.put(data)

    def test_host_disconnect_expires_rates_without_another_upload(self):
        self.store.put(snapshot())
        self.now = 16
        state = self.store.state()
        self.assertFalse(state["hosts"][0]["online"])
        self.assertEqual(state["endpoints"][0]["status"], "stale")
        self.assertIsNone(state["topics"][0]["pub_inter_hz"])

    def test_restart_replaces_host_without_replaying_old_session(self):
        first = snapshot()
        self.store.put(first)
        second = deepcopy(first)
        second["agent_session"] = "session-b"
        self.assertTrue(self.store.put(second))
        first["sequence"] = 2
        self.assertFalse(self.store.put(first))
        self.assertEqual(len(self.store.state()["hosts"]), 1)

    def test_empty_snapshot_clears_previous_containers_and_remains_online(self):
        data = snapshot()
        self.store.put(data)
        data.update(sequence=2, containers=[])
        self.store.put(data)
        state = self.store.state()
        self.assertTrue(state["hosts"][0]["online"])
        self.assertEqual(state["endpoints"], [])

    def test_unknown_domain_remains_unknown(self):
        data = snapshot()
        del data["containers"][0]["processes"][0]["window"]["domain_id"]
        self.store.put(data)
        self.assertIsNone(self.store.state()["endpoints"][0]["domain_id"])

    def test_invalid_rate_is_rejected_without_replacing_good_data(self):
        self.store.put(snapshot())
        data = snapshot()
        data["sequence"] = 2
        data["containers"][0]["processes"][0]["window"]["endpoints"][0]["inter_hz"] = float("nan")
        with self.assertRaises(ValueError):
            self.store.put(data)
        self.assertEqual(self.store.state()["endpoints"][0]["inter_hz"], 20)

    def test_only_offline_hosts_can_be_removed(self):
        self.store.put(snapshot())
        with self.assertRaisesRegex(ValueError, "online"):
            self.store.remove_host("host")
        self.now = 16
        self.store.remove_host("host")
        self.assertEqual(self.store.state()["hosts"], [])

    def test_stale_container_can_be_hidden_and_returns_with_fresh_data(self):
        self.store.put(snapshot())
        with self.assertRaisesRegex(ValueError, "live"):
            self.store.remove_container("host", "container")
        self.now = 16
        self.store.remove_container("host", "container")
        self.assertEqual(self.store.state()["endpoints"], [])
        data = snapshot()
        data["sequence"] = 2
        self.store.put(data)
        self.assertEqual(len(self.store.state()["endpoints"]), 1)

    def test_reset_clears_all_monitor_state(self):
        self.store.put(snapshot())
        self.store.reset()
        state = self.store.state()
        self.assertEqual({key: state[key] for key in ("hosts", "endpoints", "topics", "warnings")},
                         {"hosts": [], "endpoints": [], "topics": [], "warnings": []})

    def replacement(self, old_status="exited", new_status="live", new_domain=42):
        data = snapshot()
        old = data["containers"][0]["processes"][0]
        old.update(status=old_status, age_s=100 if old_status != "live" else 2)
        current = deepcopy(old)
        current.update(pid=34, source_id="host/container/run/34/2", status=new_status, age_s=1)
        current["window"].update(ts_ns="6000000000", domain_id=new_domain)
        data["containers"][0]["processes"].append(current)
        return data

    def test_new_pid_retires_old_node_from_processes_endpoints_and_warnings(self):
        self.store.put(self.replacement())
        state = self.store.state()
        self.assertEqual([p["pid"] for p in state["hosts"][0]["snapshot"]["containers"][0]["processes"]], [34])
        self.assertEqual([row["pid"] for row in state["endpoints"]], [34])
        self.assertEqual(state["warnings"], [])

    def test_finished_instances_do_not_keep_their_nodes_or_endpoints(self):
        self.store.put(self.replacement(new_status="exited"))
        state = self.store.state()
        self.assertEqual(state["endpoints"], [])
        self.assertTrue(all(not process["window"]["nodes"]
                            for process in state["hosts"][0]["snapshot"]["containers"][0]["processes"]))

    def test_replacing_one_node_preserves_other_nodes_in_old_shared_process(self):
        data = self.replacement(old_status="stale")
        old = data["containers"][0]["processes"][0]
        old["window"]["nodes"].append("/keep")
        old["window"]["endpoints"].append(dict(old["window"]["endpoints"][0], id=2, node="/keep"))
        self.store.put(data)
        state = self.store.state()
        remaining = state["hosts"][0]["snapshot"]["containers"][0]["processes"][0]
        self.assertEqual(remaining["window"]["nodes"], ["/keep"])
        self.assertEqual([endpoint["node"] for endpoint in remaining["window"]["endpoints"]], ["/keep"])
        self.assertEqual(state["warnings"][0]["nodes"], ["/keep"])

    def test_retired_node_does_not_return_when_replacement_stops(self):
        data = self.replacement()
        self.store.put(data)
        data["sequence"] = 2
        data["containers"][0]["processes"][1].update(status="stale", age_s=30)
        self.store.put(data)
        self.assertEqual([row["pid"] for row in self.store.state()["endpoints"]], [34])
        data["sequence"] = 3
        data["containers"][0]["processes"].pop()
        self.store.put(data)
        self.assertEqual(self.store.state()["endpoints"], [])
        self.store.reset()
        self.assertEqual(self.store.retired_nodes, set())

    def test_simultaneous_live_instances_are_preserved(self):
        self.store.put(self.replacement(old_status="live"))
        self.assertEqual(len(self.store.state()["endpoints"]), 2)

    def test_same_name_in_other_or_unknown_domain_is_preserved(self):
        for domain in (43, None):
            self.store.reset()
            data = self.replacement(old_status="stale", new_domain=domain)
            if domain is None:
                data["containers"][0]["processes"][0]["window"]["domain_id"] = None
            self.store.put(data)
            self.assertEqual(len(self.store.state()["endpoints"]), 2)

    def test_replacement_across_hosts_and_containers(self):
        old = snapshot()
        old["containers"][0]["processes"][0].update(status="exited", age_s=100)
        self.store.put(old)
        new = snapshot()
        new.update(host_id="other")
        new["containers"][0].update(id="new-container", name="new-demo")
        new["containers"][0]["processes"][0]["source_id"] = "other/new-container/run/15/1"
        self.store.put(new)
        state = self.store.state()
        self.assertEqual([row["host"] for row in state["endpoints"]], ["other"])


class RateWarningTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.store = SnapshotStore(clock=lambda: self.now)

    def window(self, sequence, rates=(80, 60), *, stamp=None, domain=42, partial=False, publish=100, intra_rates=None):
        self.now = sequence * 5
        data = snapshot()
        data["sequence"] = sequence
        window = data["containers"][0]["processes"][0]["window"]
        window.update(ts_ns=str(stamp or sequence * 5_000_000_000), domain_id=domain, partial=partial)
        window["endpoints"][0].update(inter_hz=publish, intra_hz=publish)
        intra_rates = intra_rates or (0,) * len(rates)
        window["endpoints"] += [dict(topic="/scan", node="/listener", side="recv", id=i + 3,
                                     inter_hz=rate, intra_hz=intra_rates[i]) for i, rate in enumerate(rates)]
        self.store.put(data)
        return data

    def test_warning_error_thresholds_and_recovery_per_endpoint(self):
        for sequence in (1, 2):
            self.window(sequence)
            self.assertEqual(self.store.state()["warnings"], [])
        self.window(3)
        issues = self.store.state()["warnings"]
        self.assertEqual([(i["id"], i["severity"]) for i in issues], [(3, "warning"), (4, "error")])
        self.assertEqual(issues[0]["expected_hz"], 100)  # Inter/intra are not added.
        self.assertEqual(self.store.state(25, 50)["warnings"][0]["severity"], "warning")
        self.assertEqual(len(self.store.state(25, 50)["warnings"]), 1)
        self.window(4, rates=(100, 100))
        self.assertEqual(self.store.state()["warnings"], [])

    def test_mixed_receive_transports_are_summed_without_adding_duplicate_publish_paths(self):
        for sequence in (1, 2, 3):
            self.window(sequence, rates=(80,), intra_rates=(20,))
        self.assertEqual(self.store.state()["warnings"], [])
        self.assertEqual(self.store.state()["topics"][0]["pub_hz"], 100)
        self.assertEqual(self.store.state()["topics"][0]["recv_min_hz"], 100)
        for sequence in (4, 5, 6):
            self.window(sequence, rates=(50,), intra_rates=(20,))
        issue = self.store.state()["warnings"][0]
        self.assertEqual((issue["expected_hz"], issue["received_hz"], issue["deficit_percent"]), (100, 70, 30))

    def test_repeated_windows_and_browser_polls_do_not_advance_evidence(self):
        for sequence in range(1, 6):
            self.window(sequence, stamp=5_000_000_000)
            self.assertEqual(self.store.state()["warnings"], [])
        self.assertTrue(all(len(history) == 1 for history in self.store.rate_warnings.samples.values()))

    def test_partial_unknown_and_tiny_deficits_are_not_rate_issues(self):
        for options in ({"partial": True}, {"domain": None}, {"rates": (0.9,), "publish": 1}):
            self.store.reset()
            for sequence in (1, 2, 3):
                self.window(sequence, **options)
            self.assertEqual(self.store.state()["warnings"], [])

    def test_stale_data_is_not_reported_as_receive_loss_and_removal_clears_issues(self):
        for sequence in (1, 2, 3):
            self.window(sequence)
        self.now += 16
        issues = self.store.state()["warnings"]
        self.assertEqual([issue["kind"] for issue in issues], ["host_offline"])
        self.store.remove_host("host")
        self.assertEqual(self.store.state()["warnings"], [])
        self.assertEqual(self.store.rate_warnings.samples, {})

    def test_window_gap_and_publisher_membership_changes_reset_evidence(self):
        for sequence in (1, 2, 5):
            self.window(sequence)
        self.assertEqual(self.store.state()["warnings"], [])
        data = self.window(6)
        data["sequence"] = 7
        window = data["containers"][0]["processes"][0]["window"]
        window["ts_ns"] = str(35_000_000_000)
        window["endpoints"][0]["id"] = 99
        self.store.put(data)
        self.assertEqual(self.store.state()["warnings"], [])

    def test_rates_from_other_domains_are_not_added(self):
        other = snapshot()
        other.update(host_id="other")
        other["containers"][0]["processes"][0]["source_id"] = "other/container/process"
        other["containers"][0]["processes"][0]["window"]["domain_id"] = 43
        self.store.put(other)
        for sequence in (1, 2, 3):
            self.window(sequence, rates=(100,))
        self.assertFalse(any(issue["kind"] == "receive_rate" for issue in self.store.state()["warnings"]))

    def test_publisher_rates_are_summed_across_hosts(self):
        other = snapshot()
        other.update(host_id="other")
        process = other["containers"][0]["processes"][0]
        process["source_id"] = "other/container/process"
        process["window"]["endpoints"][0]["inter_hz"] = 10
        for sequence in (1, 2, 3):
            self.now = sequence * 5
            other["sequence"] = sequence
            process["window"]["ts_ns"] = str(sequence * 5_000_000_000)
            self.store.put(other)
            self.window(sequence, rates=(15,), publish=20)
        issues = self.store.state()["warnings"]
        self.assertEqual(len(issues), 1)
        self.assertEqual((issues[0]["expected_hz"], issues[0]["received_hz"], issues[0]["severity"]), (30, 15, "error"))

    def test_threshold_validation(self):
        for warning, error in ((30, 10), (10, 10), (-1, 30), (10, 101), (float("nan"), 30)):
            with self.assertRaises(ValueError):
                self.store.state(warning, error)

    def test_idle_process_without_observed_nodes_or_endpoints_does_not_raise_stale_warning(self):
        data = snapshot()
        process = data["containers"][0]["processes"][0]
        process.update(status="stale", age_s=100)
        process["window"]["endpoints"] = []
        process["window"]["nodes"] = []
        self.store.put(data)
        self.assertEqual(self.store.state()["warnings"], [])

    def test_ignore_restore_and_reset_of_specific_issue(self):
        for sequence in (1, 2, 3):
            self.window(sequence, rates=(80,))
        issue = self.store.state()["warnings"][0]
        self.store.ignore_warning(issue["key"])
        for sequence in (4, 5, 6):
            self.window(sequence, rates=(50,))
        issue = self.store.state()["warnings"][0]
        self.assertEqual(issue["severity"], "error")
        self.assertTrue(issue["ignored"])
        self.store.restore_warning(issue["key"])
        self.assertFalse(self.store.state()["warnings"][0]["ignored"])
        self.store.ignore_warning(issue["key"])
        self.store.reset()
        self.assertEqual(self.store.ignored_warnings, set())


class HTTPTests(unittest.TestCase):
    def test_server_handles_container_termination_signal(self):
        child = subprocess.Popen([sys.executable, "-m", "pulse_web", "--bind", "127.0.0.1", "--port", "0"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertIn("listening", child.stdout.readline())
            child.send_signal(signal.SIGTERM)
            self.assertEqual(child.wait(timeout=3), 0)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()
            child.stderr.close()

    def setUp(self):
        self.server = Server(("127.0.0.1", 0))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def test_real_agent_post_then_browser_state_and_static_assets(self):
        send_snapshot(self.url + "/api/v1/snapshots", snapshot(), 2)
        with urlopen(self.url + "/api/v1/state") as response:
            state = json.load(response)
        self.assertEqual(state["endpoints"][0]["inter_hz"], 20)
        for path, content in (("/", b"PULSE"), ("/app.js", b"renderGraph"),
                              ("/style.css", b"--accent"), ("/healthz", b"ok")):
            with urlopen(self.url + path) as response:
                self.assertIn(content, response.read())

    def test_malformed_snapshot_has_an_explicit_400_response(self):
        request = Request(self.url + "/api/v1/snapshots", b"{}", method="POST")
        with self.assertRaises(HTTPError) as error:
            urlopen(request)
        self.assertEqual(error.exception.code, 400)
        error.exception.close()

    def test_reset_http_endpoint(self):
        send_snapshot(self.url + "/api/v1/snapshots", snapshot(), 2)
        with urlopen(Request(self.url + "/api/v1/state", method="DELETE")) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.server.store.state()["hosts"], [])

    def test_warning_threshold_query_validation(self):
        with urlopen(self.url + "/api/v1/state?warning_percent=20&error_percent=50") as response:
            self.assertEqual(json.load(response)["warnings"], [])
        with self.assertRaises(HTTPError) as error:
            urlopen(self.url + "/api/v1/state?warning_percent=50&error_percent=20")
        self.assertEqual(error.exception.code, 400)
        error.exception.close()

    def test_ignore_and_restore_warning_over_http(self):
        data = snapshot()
        data["containers"][0]["processes"][0].update(status="stale", age_s=100)
        send_snapshot(self.url + "/api/v1/snapshots", data, 2)
        issue = self.server.store.state()["warnings"][0]
        with urlopen(Request(self.url + "/api/v1/warnings/ignore", json.dumps({"key": issue["key"]}).encode(),
                             headers={"Content-Type": "application/json"}, method="POST")) as response:
            self.assertEqual(response.status, 200)
        self.assertTrue(self.server.store.state()["warnings"][0]["ignored"])
        with urlopen(Request(self.url + "/api/v1/warnings/ignored/" + issue["key"], method="DELETE")) as response:
            self.assertEqual(response.status, 200)
        self.assertFalse(self.server.store.state()["warnings"][0]["ignored"])


class AgentTests(unittest.TestCase):
    def options(self, *args):
        return parser().parse_args(["agent", "--interval", "0.01", *args])

    def empty(self):
        data = snapshot()
        data["containers"] = []
        for key in ("agent_session", "sequence", "interval_s"):
            del data[key]
        return data

    def test_no_containers_is_a_successful_heartbeat(self):
        with patch("pulse_docker.agent.Docker"), patch("pulse_docker.agent.collect", return_value=self.empty()), \
             patch("pulse_docker.agent.send_snapshot") as send, patch("sys.stdout", new_callable=StringIO):
            self.assertEqual(run(self.options("--once")), 0)
        self.assertEqual(send.call_args.args[1]["containers"], [])

    def test_server_outage_recovers_with_new_snapshot_and_same_agent_session(self):
        with patch("pulse_docker.agent.Docker"), patch("pulse_docker.agent.collect", side_effect=[self.empty(), self.empty()]), \
             patch("pulse_docker.agent.send_snapshot", side_effect=[URLError("offline"), None]) as send, \
             patch("pulse_docker.agent.time.sleep", side_effect=[None, KeyboardInterrupt]), \
             patch("sys.stdout", new_callable=StringIO), patch("sys.stderr", new_callable=StringIO):
            with self.assertRaises(KeyboardInterrupt):
                run(self.options())
        first, second = [call.args[1] for call in send.call_args_list]
        self.assertEqual(first["agent_session"], second["agent_session"])
        self.assertEqual([first["sequence"], second["sequence"]], [1, 2])

    def test_missing_docker_socket_recovers_instead_of_exiting(self):
        with patch("pulse_docker.agent.Docker", side_effect=[DockerError("socket missing"), object()]), \
             patch("pulse_docker.agent.collect", return_value=self.empty()), \
             patch("pulse_docker.agent.send_snapshot") as send, \
             patch("pulse_docker.agent.time.sleep", side_effect=[None, KeyboardInterrupt]), \
             patch("sys.stdout", new_callable=StringIO), patch("sys.stderr", new_callable=StringIO):
            with self.assertRaises(KeyboardInterrupt):
                run(self.options())
        first, second = [call.args[1] for call in send.call_args_list]
        self.assertIn("collection_error", first)
        self.assertNotIn("collection_error", second)


if __name__ == "__main__":
    unittest.main()
