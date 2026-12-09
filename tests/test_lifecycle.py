"""Current entity membership is independent of whether the component process exits."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from pulse_docker.reader import read_directory
from pulse_web.store import SnapshotStore
from test_web import snapshot


def endpoint(identifier, node, side="recv", rate=20):
    return {"topic": "/scan", "node": node, "side": side, "id": identifier,
            "inter_hz": rate, "intra_hz": 0}


class EntityLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / "topic_freq.7.log"
        self.store = SnapshotStore(clock=lambda: 0)
        self.sequence = 0
        self.info = {"running": True, "process_age_s": 100, "start_ticks": 10,
                     "comm": "component_container"}

    def update(self, nodes, endpoints, *, age=0, topics=None):
        self.sequence += 1
        window = {"ts_ns": str(time.time_ns() - int(age * 1e9)), "window_s": 5,
                  "domain_id": 42, "nodes": nodes, "endpoints": endpoints,
                  "topics": topics or [], "warns": []}
        with self.path.open("a") as stream:
            stream.write(json.dumps(window) + "\n")
        with patch("pulse_docker.reader.process_info", return_value=self.info):
            result = read_directory(self.root)
        self.assertEqual(result["errors"], [])
        process = result["processes"][0]
        process["source_id"] = "host/container/run/7/10"
        data = snapshot()
        data["sequence"] = self.sequence
        data["containers"][0]["processes"] = [process]
        self.store.put(data)
        return self.store.state()

    def test_unloaded_component_disappears_while_other_nodes_and_pid_stay(self):
        first = endpoint(1, "/first")
        second = endpoint(2, "/second")
        self.update(["/first", "/second"], [first, second])
        state = self.update(["/second"], [second])
        process = state["hosts"][0]["snapshot"]["containers"][0]["processes"][0]
        self.assertEqual((process["pid"], process["status"]), (7, "live"))
        self.assertEqual(process["window"]["nodes"], ["/second"])
        self.assertEqual([(row["node"], row["id"]) for row in state["endpoints"]],
                         [("/second", 2)])

    def test_destroying_one_publisher_or_subscription_preserves_the_node(self):
        for side in ("pub", "recv"):
            with self.subTest(side=side):
                first = endpoint(1, "/node", side)
                second = endpoint(2, "/node", side)
                self.update(["/node"], [first, second])
                state = self.update(["/node"], [second])
                self.assertEqual([row["id"] for row in state["endpoints"]], [2])
                process = state["hosts"][0]["snapshot"]["containers"][0]["processes"][0]
                self.assertEqual(process["window"]["nodes"], ["/node"])
                self.assertEqual(process["status"], "live")

    def test_recreated_subscription_does_not_restore_its_previous_id(self):
        self.update(["/node"], [endpoint(1, "/node")])
        empty = self.update(["/node"], [])
        self.assertEqual(empty["endpoints"], [])
        process = empty["hosts"][0]["snapshot"]["containers"][0]["processes"][0]
        self.assertEqual(process["window"]["nodes"], ["/node"])
        state = self.update(["/node"], [endpoint(2, "/node")])
        self.assertEqual([row["id"] for row in state["endpoints"]], [2])

    def test_last_endpoint_removal_ignores_sticky_topic_receive_zero(self):
        self.update(["/node"], [endpoint(1, "/node")])
        state = self.update([], [], topics=[{"topic": "/scan", "recv_inter_hz": 0}])
        self.assertEqual(state["endpoints"], [])
        self.assertEqual(state["topics"], [])
        process = state["hosts"][0]["snapshot"]["containers"][0]["processes"][0]
        self.assertEqual(process["status"], "live")
        self.assertEqual(process["window"]["nodes"], [])

    def test_existing_zero_hz_subscription_is_not_removed(self):
        self.update(["/node"], [endpoint(1, "/node")])
        state = self.update(["/node"], [endpoint(1, "/node", rate=0)])
        self.assertEqual(len(state["endpoints"]), 1)
        self.assertEqual(state["endpoints"][0]["inter_hz"], 0)
        self.assertEqual(state["endpoints"][0]["status"], "live")

    def test_stale_but_running_process_is_not_assumed_to_have_destroyed_entities(self):
        state = self.update(["/node"], [endpoint(1, "/node")], age=30)
        self.assertEqual(len(state["endpoints"]), 1)
        self.assertEqual(state["endpoints"][0]["status"], "stale")

    def test_exited_process_drops_entities_but_keeps_process_metadata_and_log(self):
        self.update(["/node"], [endpoint(1, "/node")])
        self.info.update(running=False, start_ticks=None, comm=None)
        state = self.update(["/node"], [endpoint(1, "/node")])
        self.assertEqual(state["endpoints"], [])
        self.assertEqual(state["topics"], [])
        process = state["hosts"][0]["snapshot"]["containers"][0]["processes"][0]
        self.assertEqual((process["pid"], process["status"]), (7, "exited"))
        self.assertEqual(process["window"]["nodes"], [])
        self.assertEqual(json.loads(self.path.read_text().splitlines()[-1])["nodes"], ["/node"])

    def test_server_clears_final_entities_from_older_agents(self):
        for status, running in (("exited", False), ("live", False)):
            with self.subTest(status=status):
                data = snapshot()
                data["sequence"] = self.sequence = self.sequence + 1
                original = deepcopy(data)
                process = data["containers"][0]["processes"][0]
                process.update(status=status, running=running)
                self.store.put(data)
                state = self.store.state()
                self.assertEqual(state["endpoints"], [])
                current = state["hosts"][0]["snapshot"]["containers"][0]["processes"][0]
                self.assertEqual(current["status"], "exited")
                self.assertEqual(current["window"]["nodes"], [])
                self.assertEqual(process["window"], original["containers"][0]["processes"][0]["window"])
