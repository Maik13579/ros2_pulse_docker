from copy import deepcopy
import json
import unittest

from pulse_docker.cli import parser, view
from pulse_docker.collect import collect, endpoints, environment_domain_id, topic_summary
from pulse_docker.docker import DockerError
from pulse_web.store import SnapshotStore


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

    def test_reported_domain_takes_priority_over_environment(self):
        self.assertEqual([r["domain_id"] for r in endpoints(self.snapshot)], [42, 43])
        unknown = deepcopy(self.snapshot)
        for c in unknown["containers"]:
            del c["processes"][0]["window"]["domain_id"]
        self.assertTrue(all(r["domain_id"] is None for r in endpoints(unknown)))
        self.assertEqual(len(topic_summary(endpoints(unknown))), 2)

    def test_environment_fallback_reunites_publishers_and_subscribers(self):
        class MissingDomainDocker(FakeDocker):
            def __init__(self, explicit_null):
                self.explicit_null = explicit_null
                self.exec_calls = 0

            def inspect(self, cid):
                detail = super().inspect(cid)
                detail["Config"]["Env"] = ["ROS_DOMAIN_ID=42"]
                return detail

            def exec(self, cid, command):
                self.exec_calls += 1
                result = json.loads(super().exec(cid, command))
                window = result["processes"][0]["window"]
                if cid == "bbb":
                    window.pop("domain_id")
                    if self.explicit_null:
                        window["domain_id"] = None
                    window["nodes"] = ["/listener"]
                    window["endpoints"][0].update(side="recv", node="/listener")
                return json.dumps(result)

        for explicit_null in (False, True):
            with self.subTest(explicit_null=explicit_null):
                client = MissingDomainDocker(explicit_null)
                data = collect(client, "host-a")
                windows = [c["processes"][0]["window"] for c in data["containers"]]
                self.assertEqual([w["domain_id"] for w in windows], [42, 42])
                self.assertNotIn("domain_id_source", windows[0])
                self.assertEqual(windows[1]["domain_id_source"], "environment")
                self.assertEqual(client.exec_calls, 2, "fallback adds no Docker exec calls")
                self.assertEqual(len(endpoints(data, domain=42)), 2)
                data.update(agent_session="fallback-test", sequence=1, interval_s=5)
                store = SnapshotStore(clock=lambda: 0)
                store.put(data)
                topics = store.state()["topics"]
                self.assertEqual(len(topics), 1)
                self.assertEqual((topics[0]["domain_id"], topics[0]["publishers"], topics[0]["subscriptions"]), (42, 1, 1))

    def test_environment_fallback_does_not_replace_reported_zero(self):
        class DefaultDomainDocker(FakeDocker):
            def exec(self, cid, command):
                result = json.loads(super().exec(cid, command))
                result["processes"][0]["window"]["domain_id"] = 0
                return json.dumps(result)
        self.assertEqual([r["domain_id"] for r in endpoints(collect(DefaultDomainDocker(), "host"))], [0, 0])

    def test_unknown_domains_stay_separate_without_a_valid_environment_fallback(self):
        class UnknownDomainDocker(FakeDocker):
            def inspect(self, cid):
                detail = super().inspect(cid)
                detail["Config"]["Env"] = [] if cid == "aaa" else ["ROS_DOMAIN_ID=invalid"]
                return detail

            def exec(self, cid, command):
                result = json.loads(super().exec(cid, command))
                result["processes"][0]["window"].pop("domain_id")
                return json.dumps(result)

        rows = endpoints(collect(UnknownDomainDocker(), "host"))
        self.assertEqual([r["domain_id"] for r in rows], [None, None])
        self.assertEqual(len(topic_summary(rows)), 2)

    def test_environment_domain_parsing_does_not_guess_missing_or_invalid_values(self):
        for raw, expected in (("0", 0), ("42", 42), (" 42 \n", 42), ("+42", 42),
                              ("010", 8), ("0x10", 16), ("", None), (" ", None),
                              ("-1", None), ("42junk", None), ("0o10", None),
                              ("08", None), ("1_000", None), (str(2**64 - 1), None)):
            with self.subTest(raw=raw):
                self.assertEqual(environment_domain_id(["OTHER=value", "ROS_DOMAIN_ID=" + raw]), expected)
        self.assertIsNone(environment_domain_id(None))
        self.assertIsNone(environment_domain_id(["OTHER=value"]))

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
