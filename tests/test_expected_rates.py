from copy import deepcopy
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from pulse_web.rate_config import (ConfigConflict, ExpectedRatesFile, dump_yaml,
                                   load_yaml, rate_bounds, validate_config)
from pulse_web.server import Server
from pulse_web.store import SnapshotStore
from test_web import snapshot


def config(rate=None, pubs=None, subs=None):
    return {"version": 1, "topics": {"/scan": {"expected_rate": rate, "pub": pubs or {}, "sub": subs or {}}}}


class ConfigTests(unittest.TestCase):
    def test_numeric_rates_ranges_and_yaml_round_trip(self):
        value = validate_config(config(20.0, {"/source": "10.0 - 15"}, {"/listener": "0"}))
        self.assertEqual(value["topics"]["/scan"]["expected_rate"], "20.0")
        self.assertEqual(rate_bounds("1e-2-2e+1"), (.01, 20))
        self.assertEqual(load_yaml(dump_yaml(value)), value)
        self.assertEqual(load_yaml('''# editable config
version: 1
topics:
  /scan:
    expected_rate: # optional
    pub:
      '/source': 10-15 # Hz
    sub: {}
'''), validate_config(config(None, {"/source": "10-15"})))

    def test_invalid_rates_and_empty_endpoint_rules_are_rejected(self):
        for rate in ("", None, True, -1, "nan", "inf", "20-10", "10-", {}, float("inf")):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                validate_config(config(None, {"/source": rate}))
        for text in ('version: 1\ntopics: {}\ntopics: {}',
                     'version: 1\ntopics: !!python/object:foo {}',
                     'version: 1\ntopics:\n\t/scan: {}',
                     'version: 1\ntopics: []',
                     'version: 1\ntopics:\n  /scan:\n     expected_rate: 20\n   pub: {}',
                     'version: 1\ntopics:\n  /scan:\n    expected_rate: "unfinished'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                load_yaml(text)

    def test_atomic_save_restart_conflict_and_failed_write(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "expected_rates.yaml"
            file = ExpectedRatesFile(path)
            revision = file.revision
            saved = file.save(config("20"), revision)
            self.assertEqual(ExpectedRatesFile(path).document(), saved)
            with self.assertRaises(ConfigConflict):
                file.save(config("30"), revision)
            with patch("pulse_web.rate_config.os.replace", side_effect=OSError("read only")), self.assertRaises(OSError):
                file.save(config("30"), saved["revision"])
            self.assertEqual(file.document(), saved)
            self.assertEqual(ExpectedRatesFile(path).document(), saved)
            self.assertEqual([p.name for p in Path(directory).iterdir()], ["expected_rates.yaml"])


class ExpectedRateTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.store = SnapshotStore(clock=lambda: self.now)

    def configure(self, value):
        self.store.save_expected_config(dict(value, revision=self.store.expected_config()["revision"]))

    def window(self, sequence, pubs=(20,), subs=(), *, domain=42, status="live", partial=False, host="host", node="/listener", sub_intra=0, stamp=None):
        self.now = sequence * 5
        data = snapshot()
        data.update(sequence=sequence, host_id=host)
        process = data["containers"][0]["processes"][0]
        process.update(status=status, source_id=host + "/container/process")
        process["window"].update(ts_ns=str(stamp or sequence * 5_000_000_000), domain_id=domain, partial=partial)
        process["window"]["endpoints"] = [dict(topic="/scan", node="/source", side="pub", id=i + 1,
            inter_hz=rate, intra_hz=rate) for i, rate in enumerate(pubs)] + [dict(topic="/scan", node=node,
            side="recv", id=i + 100, inter_hz=rate, intra_hz=sub_intra) for i, rate in enumerate(subs)]
        self.store.put(data)
        return data

    def issues(self, warning=10, error=30):
        return [issue for issue in self.store.state(warning, error)["warnings"] if issue.get("configured")]

    def test_topic_default_checks_each_subscription_and_never_sums_node_endpoints(self):
        self.configure(config("20"))
        for sequence in (1, 2):
            self.window(sequence, subs=(20, 20, 8))
            self.assertEqual(self.issues(), [])
        self.window(3, subs=(20, 20, 8))
        issue, = self.issues()
        self.assertEqual((issue["side"], issue["id"], issue["received_hz"], issue["severity"]), ("recv", 102, 8, "error"))
        self.assertEqual(len(self.store.state()["warnings"]), 1, "explicit checks replace inferred receive checks")

    def test_publisher_rule_checks_each_endpoint_and_topic_sums_logical_rates(self):
        self.configure(config("20", {"/source": "10"}))
        for sequence in (1, 2, 3):
            self.window(sequence, pubs=(10, 5))
        issues = self.issues()
        self.assertEqual([(i["kind"], i.get("id"), i["received_hz"]) for i in issues],
                         [("expected_endpoint_rate", 2, 5), ("expected_topic_rate", None, 15)])
        self.assertEqual(len(issues[-1]["affected"]), 2)

    def test_node_override_replaces_topic_default_and_inferred_expectation(self):
        self.configure(config("20", subs={"/listener": "5"}))
        for sequence in (1, 2, 3):
            self.window(sequence, subs=(5, 5))
        self.assertEqual(self.store.state()["warnings"], [])
        for sequence in (4, 5, 6):
            self.window(sequence, subs=(5, 10))
        issue, = self.issues()
        self.assertEqual((issue["id"], issue["direction"], issue["expected_hz"]), (101, "high", 5))

    def test_ranges_warn_on_both_bounds_and_respect_thresholds(self):
        for actual, severity, direction in ((9, "warning", "low"), (16.5, "warning", "high"),
                                             (7, "error", "low"), (19.5, "error", "high"), (12, None, None)):
            self.store.reset()
            self.configure(config(None, {"/source": "10-15"}))
            for sequence in (1, 2, 3):
                self.window(sequence, pubs=(actual,))
            issues = self.issues()
            self.assertEqual([(i["severity"], i["direction"]) for i in issues], [(severity, direction)] if severity else [])
        self.window(4, pubs=(25,))
        self.window(5, pubs=(25,))
        self.window(6, pubs=(25,))
        self.assertEqual(self.issues(80, 90), [])

    def test_missing_stale_partial_and_unknown_domains_do_not_raise_configured_warnings(self):
        self.configure(config("100", {"/missing": "20"}, {"/listener": "20"}))
        for options in ({"status": "stale"}, {"partial": True}, {"domain": None}, {"pubs": (), "subs": ()}):
            self.store.reset()
            for sequence in (1, 2, 3):
                self.window(sequence, subs=(0,), **options) if "subs" not in options else self.window(sequence, **options)
            self.assertEqual(self.issues(), [])
        self.window(4, subs=(0,))
        self.window(5, subs=(0,))
        self.window(6, subs=(0,))
        self.assertTrue(self.issues())
        self.now += 16
        self.assertEqual(self.issues(), [])

    def test_repeated_windows_direction_changes_gaps_and_recovery(self):
        self.configure(config(None, {"/source": "20"}))
        for sequence in (1, 2, 3):
            data = self.window(sequence, pubs=(0 if sequence % 2 else 40,))
        self.assertEqual(self.issues(), [])
        self.window(4, pubs=(0,))
        self.window(7, pubs=(0,))
        self.assertEqual(self.issues(), [])
        data = self.window(8, pubs=(0,))
        for sequence in (9, 10):
            self.window(sequence, pubs=(0,), stamp=40_000_000_000)
            self.assertEqual(self.issues(), [])
        self.window(11, pubs=(0,), stamp=45_000_000_000)
        self.assertEqual(len(self.issues()), 1)
        self.window(12, pubs=(20,), stamp=50_000_000_000)
        self.assertEqual(self.issues(), [])

    def test_multi_host_total_waits_for_new_windows_from_all_publishers(self):
        self.configure(config("40"))
        for sequence in (1, 2, 3):
            self.window(sequence, pubs=(10,), host="one")
            self.window(sequence, pubs=(10,), host="two")
        issue, = self.issues()
        self.assertEqual((issue["received_hz"], issue["expected_hz"]), (20, 40))
        self.assertEqual(len(self.store.expected_warnings.samples[("topic", 42, "/scan")]), 3)

    def test_domains_are_evaluated_independently_and_sub_paths_add(self):
        self.configure(config("20"))
        for sequence in (1, 2, 3):
            self.window(sequence, pubs=(20,), subs=(20,), domain=42, host="one")
            self.window(sequence, pubs=(5,), domain=43, host="two")
        issue, = self.issues()
        self.assertEqual((issue["domain_id"], issue["received_hz"]), (43, 5))
        self.store.reset()
        for sequence in (1, 2, 3):
            self.window(sequence, subs=(10,), sub_intra=10)
        self.assertEqual(self.issues(), [])

    def test_save_and_reset_keep_config_but_clear_old_warning_evidence(self):
        self.configure(config("100"))
        for sequence in (1, 2, 3):
            self.window(sequence)
        self.assertTrue(self.issues())
        self.configure(config("20"))
        self.assertEqual(self.issues(), [])
        self.store.reset()
        self.assertEqual(self.store.expected_config()["topics"]["/scan"]["expected_rate"], "20")


class ExpectedRatesHTTPTests(unittest.TestCase):
    def test_save_validation_conflict_and_persistence_over_http(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "expected_rates.yaml"
            server = Server(("127.0.0.1", 0), SnapshotStore(expected_rates=ExpectedRatesFile(path)))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = f"http://127.0.0.1:{server.server_port}/api/v1/expected-rates"
            try:
                with urlopen(url) as response:
                    initial = json.load(response)
                body = dict(config("10-15", {"/source": "10"}), revision=initial["revision"])
                def save(value):
                    return urlopen(Request(url, json.dumps(value).encode(), method="POST", headers={"Content-Type": "application/json"}))
                with save(body) as response:
                    saved = json.load(response)
                self.assertEqual(ExpectedRatesFile(path).document(), saved)
                for invalid, status in ((body, 409), (dict(config("bad"), revision=saved["revision"]), 400)):
                    with self.assertRaises(HTTPError) as error:
                        save(invalid)
                    self.assertEqual(error.exception.code, status)
                    error.exception.close()
                with urlopen(url.replace("expected-rates", "state")) as response:
                    self.assertEqual(json.load(response)["expected_rates"], saved)
                with urlopen(url.replace("/api/v1/expected-rates", "/expected-rates.js")) as response:
                    self.assertIn(b"ExpectedRates", response.read())
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
