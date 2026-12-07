"""Sustained configured-rate checks, per endpoint and per domain/topic."""

from collections import defaultdict, deque

from pulse_docker.collect import endpoint_hz
from .rate_config import rate_bounds
from .warnings import endpoint_key, identity


def endpoint_expectation(config, row):
    settings = config["topics"].get(row["topic"], {})
    side = "sub" if row["side"] == "recv" else "pub"
    rule = settings.get(side, {}).get(row.get("node"))
    return rule if rule is not None else settings.get("expected_rate") if side == "sub" else None


def candidates(rows, config):
    publishers = defaultdict(list)
    for row in rows:
        if row["domain_id"] is None or row["status"] != "live":
            continue
        if row["side"] == "pub":
            publishers[row["domain_id"], row["topic"]].append(row)
        expected = endpoint_expectation(config, row)
        if expected is not None and not row["partial"] and row["id"] is not None:
            yield ("endpoint", *endpoint_key(row)), dict(identity(row), kind="expected_endpoint_rate"), [row], expected
    for (domain, topic), pubs in publishers.items():
        expected = config["topics"].get(topic, {}).get("expected_rate")
        if expected is not None and not any(pub["partial"] or pub["id"] is None for pub in pubs):
            yield ("topic", domain, topic), {"kind": "expected_topic_rate", "domain_id": domain,
                                           "topic": topic, "affected": [identity(pub) for pub in pubs]}, pubs, expected


class ExpectedRateWarnings:
    def __init__(self):
        self.samples = {}

    def observe(self, rows, config):
        active = set()
        for key, _, members, expected in candidates(rows, config):
            active.add(key)
            history = self.samples.setdefault(key, deque(maxlen=3))
            stamps = {endpoint_key(row): (int(row["ts_ns"]), row["window_s"]) for row in members}
            if history:
                previous = history[-1]
                if expected != previous["expected_rate"] or stamps.keys() != previous["stamps"].keys():
                    history.clear()
                else:
                    gaps = {member: (stamp - previous["stamps"][member][0]) / 1e9
                            for member, (stamp, _) in stamps.items()}
                    if any(gap < 0 or gap > 1.8 * max(stamps[member][1], previous["stamps"][member][1])
                           for member, gap in gaps.items()):
                        history.clear()
                    elif any(gap == 0 for gap in gaps.values()):
                        # A multi-host total advances only after every publisher has a new window.
                        continue
            observed = sum(endpoint_hz(row) for row in members)
            low, high = rate_bounds(expected)
            direction = "low" if observed < low else "high" if observed > high else None
            bound = low if direction == "low" else high
            deviation = 100 * abs(observed - bound) / bound if bound else 100 if observed else 0
            history.append({"stamps": stamps, "expected_rate": expected, "received_hz": observed,
                            "expected_hz": bound, "expected_min_hz": low, "expected_max_hz": high,
                            "direction": direction, "deviation_percent": deviation})
        self.samples = {key: history for key, history in self.samples.items() if key in active}

    def issues(self, rows, config, warning=10, error=30):
        result = []
        for key, meta, members, expected in candidates(rows, config):
            history = self.samples.get(key, ())
            if len(history) < 3 or expected != history[-1]["expected_rate"]:
                continue
            latest = history[-1]
            if {endpoint_key(row) for row in members} != latest["stamps"].keys():
                continue
            direction = latest["direction"]
            sustained = min(sample["deviation_percent"] for sample in history)
            if not direction or any(sample["direction"] != direction for sample in history) or sustained + 1e-9 < warning:
                continue
            subject = "Topic" if key[0] == "topic" else "Publish" if members[0]["side"] == "pub" else "Receive"
            result.append(dict(meta, severity="error" if sustained + 1e-9 >= error else "warning", windows=3,
                               message=f"{subject} rate {direction}", configured=True,
                               **{field: latest[field] for field in (
                                   "expected_rate", "received_hz", "expected_hz", "expected_min_hz",
                                   "expected_max_hz", "direction", "deviation_percent")}))
        return result
