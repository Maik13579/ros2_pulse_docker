from copy import deepcopy
import json
import unittest

from pulse_docker.cli import parser, view
from pulse_docker.collect import collect, endpoints, topic_summary
from pulse_docker.docker import DockerError


class FakeDocker:
    def containers(self):
        return [{"Id": "aaa", "Names": ["/first"]}, {"Id": "bbb", "Names": ["/second"]}]

    def inspect(self, cid):
        return {"Id": cid, "Name": "/first" if cid == "aaa" else "/second",
                "Config": {"Image": "image", "Env": ["ROS_DOMAIN_ID=999"], "Labels": {
                    "pulse_docker": "/pulse", "com.docker.compose.service": "service"}},
                "State": {"Status": "running", "StartedAt": "2026-12-05T00:00:00Z"}}

    def exec(self, cid, command):
        return json.dumps({"errors": [], "processes": [{
            "pid": 7, "start_ticks": 100, "comm": "node", "running": True,
            "status": "live", "age_s": 1,
            "window": {"ts_ns": "1000000000", "window_s": 5.0,
                       "domain_id": 42 if cid == "aaa" else 43, "nodes": ["/same"],
                       "endpoints": [{"id": 1, "node": "/same", "topic": "/scan",
                                      "side": "pub", "inter_hz": 10.0, "intra_hz": 5.0}]}}]})


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.snapshot = collect(FakeDocker(), "host-a")

    def test_colliding_pids_and_endpoint_ids_are_distinct_across_containers(self):
        rows = endpoints(self.snapshot)
        self.assertEqual([r["pid"] for r in rows], [7, 7])
        self.assertNotEqual(rows[0]["source_id"], rows[1]["source_id"])

    def test_domain_comes_only_from_json(self):
        self.assertEqual([r["domain_id"] for r in endpoints(self.snapshot)], [42, 43])
        unknown = deepcopy(self.snapshot)
        for c in unknown["containers"]:
            del c["processes"][0]["window"]["domain_id"]
        self.assertTrue(all(r["domain_id"] is None for r in endpoints(unknown)))
        self.assertEqual(len(topic_summary(endpoints(unknown))), 2)

    def test_topic_names_in_different_domains_never_merge(self):
        summaries = topic_summary(endpoints(self.snapshot))
        self.assertEqual(len(summaries), 2)
        self.assertEqual([r["pub_inter_hz"] for r in summaries], [10, 10])

    def test_sum_publishers_and_keep_subscriber_range_without_double_counting_paths(self):
        rows = endpoints(self.snapshot)[:1]
        second = dict(rows[0], id=2, inter_hz=20, intra_hz=0)
        sub_a = dict(rows[0], id=3, side="recv", inter_hz=30)
        sub_b = dict(rows[0], id=4, side="recv", inter_hz=18)
        stale = dict(rows[0], id=5, inter_hz=999, status="stale")
        summary = topic_summary(rows + [second, sub_a, sub_b, stale])[0]
        self.assertEqual(summary["pub_inter_hz"], 30)
        self.assertEqual(summary["pub_intra_hz"], 5)
        self.assertEqual(summary["recv_inter_min_hz"], 18)
        self.assertEqual(summary["recv_inter_max_hz"], 30)
        self.assertEqual(summary["stale_endpoints"], 1)

    def test_missing_publishers_is_not_measured_zero(self):
        rows = endpoints(self.snapshot)[:1]
        rows[0]["side"] = "recv"
        self.assertIsNone(topic_summary(rows)[0]["pub_inter_hz"])

    def test_logical_rates_handle_pure_and_mixed_transports_per_endpoint(self):
        base = endpoints(self.snapshot)[0]
        rows = [dict(base, id=1, inter_hz=10, intra_hz=0),
                dict(base, id=2, inter_hz=0, intra_hz=20),
                dict(base, id=3, inter_hz=5, intra_hz=5),
                dict(base, id=4, side="recv", inter_hz=15, intra_hz=20),
                dict(base, id=5, side="recv", inter_hz=10, intra_hz=15)]
        summary = topic_summary(rows)[0]
        self.assertEqual(summary["pub_hz"], 35)
        self.assertEqual((summary["pub_inter_hz"], summary["pub_intra_hz"]), (15, 25))
        self.assertEqual((summary["recv_min_hz"], summary["recv_max_hz"]), (25, 35))

    def test_container_error_does_not_hide_other_container(self):
        class PartialDocker(FakeDocker):
            def exec(self, cid, command):
                if cid == "aaa":
                    raise DockerError("timeout")
                return super().exec(cid, command)
        snapshot = collect(PartialDocker(), "host")
        self.assertEqual(len(snapshot["containers"][0]["errors"]), 1)
        self.assertEqual(len(endpoints(snapshot)), 1)

    def test_invalid_label_path_is_not_executed(self):
        class InvalidPath(FakeDocker):
            def inspect(self, cid):
                result = super().inspect(cid)
                result["Config"]["Labels"]["pulse_docker"] = "relative"
                return result
            def exec(self, *args):
                raise AssertionError("must not execute")
        snapshot = collect(InvalidPath(), "host")
        self.assertTrue(all(c["errors"] for c in snapshot["containers"]))

    def test_filter_by_container_and_domain(self):
        snapshot = collect(FakeDocker(), "host", names=["first"])
        self.assertEqual(len(snapshot["containers"]), 1)
        self.assertEqual(endpoints(snapshot, domain=43), [])
        self.assertEqual(len(endpoints(snapshot, domain=42, node="/s*", topic="/scan")), 1)

    def test_node_counts_preserve_multiple_endpoints_of_same_node(self):
        snapshot = deepcopy(self.snapshot)
        record = snapshot["containers"][0]["processes"][0]["window"]
        record["endpoints"].append(dict(record["endpoints"][0], id=2, side="recv"))
        rows = view(snapshot, parser().parse_args(["nodes", "--domain", "42"]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["publishers"], 1)
        self.assertEqual(rows[0]["subscriptions"], 1)


if __name__ == "__main__":
    unittest.main()
