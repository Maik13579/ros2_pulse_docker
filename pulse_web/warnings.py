"""Bounded receive-rate evidence, keyed by source and endpoint identity."""

from collections import defaultdict, deque
import hashlib
import json
import math

from pulse_docker.collect import endpoint_hz


def thresholds(warning, error):
    warning, error = float(warning), float(error)
    if not (math.isfinite(warning) and math.isfinite(error) and 0 <= warning < error <= 100):
        raise ValueError("Thresholds must satisfy 0 <= warning < error <= 100")
    return warning, error


def endpoint_key(row):
    return row["source_id"], row["side"], row["id"]


def identity(row):
    return {key: row.get(key) for key in (
        "host", "container", "container_id", "source_id", "pid", "node",
        "domain_id", "topic", "side", "id")}


def issue_key(issue):
    fields = [issue.get(key) for key in (
        "kind", "host", "container_id", "source_id", "node", "domain_id", "topic", "side", "id")]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()[:32]


class RateWarnings:
    def __init__(self):
        self.samples = {}

    def observe(self, reported, rows):
        """Count complete receiver windows once, regardless of agent/browser polls."""
        active = {endpoint_key(row) for row in rows if row["side"] == "recv" and row["status"] == "live"}
        self.samples = {key: value for key, value in self.samples.items() if key in active}
        publishers = defaultdict(list)
        for row in rows:
            if row["side"] == "pub":
                publishers[row["domain_id"], row["topic"]].append(row)
        for row in reported:
            if row["side"] != "recv":
                continue
            key = endpoint_key(row)
            pubs = publishers[row["domain_id"], row["topic"]]
            if (row["status"] != "live" or row["partial"] or row["domain_id"] is None or row["id"] is None or
                    not pubs or any(p["status"] != "live" or p["partial"] for p in pubs)):
                self.samples.pop(key, None)
                continue
            history = self.samples.setdefault(key, deque(maxlen=3))
            if history and history[-1]["ts_ns"] == row["ts_ns"]:
                continue
            expected = sum(endpoint_hz(publisher) for publisher in pubs)
            received = endpoint_hz(row)
            members = frozenset(endpoint_key(pub) for pub in pubs)
            if history:
                gap = (int(row["ts_ns"]) - int(history[-1]["ts_ns"])) / 1e9
                if members != history[-1]["publishers"] or not 0 < gap <= 1.8 * max(row["window_s"], history[-1]["window_s"]):
                    history.clear()
            deficit = max(0, expected - received)
            history.append({"ts_ns": row["ts_ns"], "window_s": row["window_s"], "publishers": members,
                            "expected_hz": expected, "received_hz": received,
                            "deficit_percent": 100 * deficit / expected if expected else 0,
                            "missing_messages": deficit * row["window_s"]})

    def issues(self, rows, warning=10, error=30):
        warning, error = thresholds(warning, error)
        publishers = defaultdict(list)
        for row in rows:
            if row["side"] == "pub":
                publishers[row["domain_id"], row["topic"]].append(row)
        result = []
        for row in rows:
            history = self.samples.get(endpoint_key(row), ())
            if row["side"] != "recv" or row["status"] != "live" or len(history) < 3:
                continue
            pubs = publishers[row["domain_id"], row["topic"]]
            if (not pubs or any(p["status"] != "live" or p["partial"] for p in pubs) or
                    frozenset(endpoint_key(pub) for pub in pubs) != history[-1]["publishers"]):
                continue
            sustained = min(sample["deficit_percent"] for sample in history)
            if sustained < warning or any(sample["missing_messages"] <= 2 for sample in history):
                continue
            latest = history[-1]
            result.append(dict(identity(row), kind="receive_rate", message="Receive rate low",
                               severity="error" if sustained >= error else "warning", windows=3,
                               **{key: latest[key] for key in ("expected_hz", "received_hz", "deficit_percent")}))
        return result


def source_issues(hosts):
    result = []
    for host in hosts:
        base = {"host": host["host_id"]}
        if not host["online"]:
            result.append(dict(base, kind="host_offline", severity="error", message="Host offline"))
            continue
        if host["snapshot"].get("collection_error"):
            result.append(dict(base, kind="collection", severity="error", message="Docker unavailable"))
            continue
        for container in host["snapshot"]["containers"]:
            location = dict(base, container_id=container["id"], container=container["name"])
            if container["errors"]:
                result.append(dict(location, kind="collection", severity="warning", message="Container collection error"))
            for process in container["processes"]:
                if process["status"] in ("stale", "exited") and (process["window"]["endpoints"] or process["window"].get("nodes")):
                    result.append(dict(location, source_id=process["source_id"], pid=process["pid"],
                                       nodes=process["window"].get("nodes", []),
                                       domain_id=process["window"].get("domain_id"), kind="source_stale",
                                       severity="warning", message="Process data stale"))
    return result
