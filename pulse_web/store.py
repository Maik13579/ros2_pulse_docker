"""Thread-safe latest-state storage; receipt age never refreshes source data."""

from collections import deque
from copy import deepcopy
import math
import threading
import time

from pulse_docker.collect import endpoints, topic_summary
from .warnings import RateWarnings, issue_key, source_issues, thresholds
from .sources import retire_old_nodes
from .rate_config import ExpectedRatesFile
from .expected_rates import ExpectedRateWarnings, endpoint_expectation


def validate(snapshot):
    if not isinstance(snapshot, dict) or snapshot.get("schema_version") != 1:
        raise ValueError("Expected snapshot schema_version 1")
    for field in ("host_id", "agent_session"):
        value = snapshot.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise ValueError(f"Invalid {field}")
    sequence = snapshot.get("sequence")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        raise ValueError("sequence must be a positive integer")
    interval = snapshot.get("interval_s")
    if not isinstance(interval, (int, float)) or not math.isfinite(interval) or interval <= 0:
        raise ValueError("interval_s must be positive and finite")
    containers = snapshot.get("containers")
    if not isinstance(containers, list) or len(containers) > 512:
        raise ValueError("Expected at most 512 containers")
    total = 0
    for container in containers:
        if not isinstance(container, dict) or not isinstance(container.get("name"), str):
            raise ValueError("Invalid container")
        if not isinstance(container.get("id"), str) or not isinstance(container.get("errors"), list):
            raise ValueError("Invalid container identity/errors")
        processes = container.get("processes")
        if not isinstance(processes, list) or len(processes) > 512:
            raise ValueError("Invalid process list")
        for process in processes:
            if not isinstance(process, dict) or not isinstance(process.get("source_id"), str):
                raise ValueError("Invalid process identity")
            if not isinstance(process.get("pid"), int):
                raise ValueError("Invalid process PID")
            if process.get("status") not in ("live", "stale", "starting", "exited"):
                raise ValueError("Invalid process status")
            if process.get("language", "unknown") not in ("python", "cpp", "mixed", "unknown"):
                raise ValueError("Invalid process language")
            uptime = process.get("process_age_s")
            if uptime is not None and (isinstance(uptime, bool) or not isinstance(uptime, (int, float)) or not math.isfinite(uptime) or uptime < 0):
                raise ValueError("Invalid process uptime")
            resources = process.get("resources")
            if resources is not None:
                if not isinstance(resources, dict):
                    raise ValueError("Invalid process resources")
                cpu = resources.get("cpu_percent")
                if cpu is not None and (isinstance(cpu, bool) or not isinstance(cpu, (int, float)) or not math.isfinite(cpu) or cpu < 0):
                    raise ValueError("Invalid process CPU usage")
                for field in ("memory_bytes", "threads"):
                    if type(resources.get(field)) is not int or resources[field] < 0:
                        raise ValueError(f"Invalid process {field}")
                state = resources.get("state")
                if not isinstance(state, str) or len(state) != 1 or not state.isascii() or not state.isalpha():
                    raise ValueError("Invalid OS process state")
            age = process.get("age_s")
            if not isinstance(age, (int, float)) or not math.isfinite(age) or age < 0:
                raise ValueError("Invalid source age")
            window = process.get("window")
            if not isinstance(window, dict) or not isinstance(window.get("endpoints"), list):
                raise ValueError("Invalid Pulse window")
            period = window.get("window_s")
            if not isinstance(period, (int, float)) or not math.isfinite(period) or period <= 0:
                raise ValueError("Invalid window_s")
            if not str(window.get("ts_ns", "")).isdigit():
                raise ValueError("Invalid window timestamp")
            domain = window.get("domain_id")
            if domain is not None and (isinstance(domain, bool) or not isinstance(domain, int) or domain < 0):
                raise ValueError("Invalid domain_id")
            if not isinstance(window.get("nodes", []), list):
                raise ValueError("Invalid node list")
            if any(not isinstance(node, str) for node in window.get("nodes", [])):
                raise ValueError("Invalid node name")
            for endpoint in window["endpoints"]:
                if not isinstance(endpoint, dict) or not isinstance(endpoint.get("topic"), str):
                    raise ValueError("Invalid endpoint")
                if endpoint.get("side") not in ("pub", "recv"):
                    raise ValueError("Invalid endpoint side")
                if endpoint.get("node") is not None and not isinstance(endpoint["node"], str):
                    raise ValueError("Invalid endpoint node")
                identifier = endpoint.get("id")
                if identifier is not None and (isinstance(identifier, bool) or not isinstance(identifier, int) or identifier < 0):
                    raise ValueError("Invalid endpoint ID")
                for field in ("inter_hz", "intra_hz"):
                    rate = endpoint.get(field)
                    if not isinstance(rate, (int, float)) or not math.isfinite(rate) or rate < 0:
                        raise ValueError("Invalid endpoint rate")
            total += len(window["endpoints"])
    if total > 20000:
        raise ValueError("Snapshot exceeds 20000 endpoints")


class SnapshotStore:
    def __init__(self, clock=time.monotonic, expected_rates=None):
        self.clock = clock
        self.lock = threading.Lock()
        self.hosts = {}
        self.hidden_containers = {}
        self.rate_warnings = RateWarnings()
        self.ignored_warnings = set()
        self.retired_nodes = set()
        self.expected_rates = expected_rates or ExpectedRatesFile()
        self.expected_warnings = ExpectedRateWarnings()

    def put(self, snapshot):
        validate(snapshot)
        host, session = snapshot["host_id"], snapshot["agent_session"]
        with self.lock:
            previous = self.hosts.get(host)
            retired = previous["retired"] if previous else deque(maxlen=32)
            if previous:
                old = previous["snapshot"]
                if session in retired:
                    return False
                if session == old["agent_session"] and snapshot["sequence"] <= old["sequence"]:
                    return False
                if session != old["agent_session"]:
                    retired.append(old["agent_session"])
            elif len(self.hosts) >= 128:
                raise ValueError("Server host limit reached")
            hidden = self.hidden_containers.get(host, set())
            # A hidden stale container returns when it produces fresh measurements.
            for container in snapshot["containers"]:
                if any(p["status"] == "live" for p in container["processes"]):
                    hidden.discard(container["id"])
            self.hosts[host] = {"snapshot": deepcopy(snapshot), "received": self.clock(), "retired": retired}
            current = self._current_state()
            self.rate_warnings.observe([row for row in current["endpoints"] if row["host"] == host], current["endpoints"])
            self.expected_warnings.observe(current["endpoints"], self.expected_rates.config)
            return True

    def state(self, warning_percent=10, error_percent=30):
        warning_percent, error_percent = thresholds(warning_percent, error_percent)
        with self.lock:
            current = self._current_state()
            inferred = [row for row in current["endpoints"] if row["side"] == "pub" or
                        endpoint_expectation(self.expected_rates.config, row) is None]
            current["warnings"] = source_issues(current["hosts"]) + self.rate_warnings.issues(
                inferred, warning_percent, error_percent) + self.expected_warnings.issues(
                    current["endpoints"], self.expected_rates.config, warning_percent, error_percent)
            current["expected_rates"] = self.expected_rates.document()
            for issue in current["warnings"]:
                issue["key"] = issue_key(issue)
                issue["ignored"] = issue["key"] in self.ignored_warnings
            return current

    def expected_config(self):
        with self.lock:
            return self.expected_rates.document()

    def save_expected_config(self, value):
        if not isinstance(value, dict):
            raise ValueError("Expected an expected-rates document")
        with self.lock:
            config = {key: item for key, item in value.items() if key != "revision"}
            saved = self.expected_rates.save(config, value.get("revision"))
            self.expected_warnings = ExpectedRateWarnings()
            self.rate_warnings = RateWarnings()
            return saved

    def ignore_warning(self, key):
        self._warning_key(key)
        with self.lock:
            if len(self.ignored_warnings) >= 10000 and key not in self.ignored_warnings:
                raise ValueError("Ignored warning limit reached")
            self.ignored_warnings.add(key)

    def restore_warning(self, key):
        self._warning_key(key)
        with self.lock:
            self.ignored_warnings.discard(key)

    @staticmethod
    def _warning_key(key):
        if not isinstance(key, str) or len(key) != 32 or any(char not in "0123456789abcdef" for char in key):
            raise ValueError("Invalid warning key")

    def _current_state(self):
        saved = deepcopy(self.hosts)
        hidden = self.hidden_containers
        now = self.clock()
        hosts, rows = [], []
        for host_id, record in sorted(saved.items()):
            snapshot = record["snapshot"]
            elapsed = max(0, now - record["received"])
            online = elapsed <= max(15, 3 * snapshot["interval_s"])
            snapshot["containers"] = [c for c in snapshot["containers"]
                                      if c["id"] not in hidden.get(host_id, set())]
            for container in snapshot["containers"]:
                for process in container["processes"]:
                    process["age_s"] += elapsed
                    if process.get("running") is False:
                        process["status"] = "exited"
                    if online and process.get("running", process["status"] != "exited") and process.get("process_age_s") is not None:
                        process["process_age_s"] += elapsed
                    if process["status"] == "live" and (
                            not online or process["age_s"] > 2 * process["window"]["window_s"] + 1):
                        process["status"] = "stale"
            hosts.append({"host_id": host_id, "online": online,
                          "last_seen_s": round(elapsed, 2), "snapshot": snapshot})
        retire_old_nodes(hosts, self.retired_nodes)
        for host in hosts:
            for container in host["snapshot"]["containers"]:
                for process in container["processes"]:
                    if process["status"] == "exited":
                        # Keep final names available for replacement retirement above, then
                        # discard their historical entities, including from older agents.
                        process["window"]["nodes"] = []
                        process["window"]["endpoints"] = []
            rows.extend(endpoints(host["snapshot"]))
        return {"hosts": hosts, "endpoints": rows, "topics": topic_summary(rows)}

    def remove_host(self, host):
        with self.lock:
            record = self.hosts.get(host)
            if record is None:
                raise KeyError(host)
            if self.clock() - record["received"] <= max(15, 3 * record["snapshot"]["interval_s"]):
                raise ValueError("Host is online")
            del self.hosts[host]
            self.hidden_containers.pop(host, None)
            self.rate_warnings.observe([], self._current_state()["endpoints"])

    def remove_container(self, host, container_id):
        current = next((h for h in self.state()["hosts"] if h["host_id"] == host), None)
        if current is None:
            raise KeyError(host)
        container = next((c for c in current["snapshot"]["containers"] if c["id"] == container_id), None)
        if container is None:
            raise KeyError(container_id)
        if current["online"] and any(p["status"] == "live" for p in container["processes"]):
            raise ValueError("Container has live measurements")
        with self.lock:
            self.hidden_containers.setdefault(host, set()).add(container_id)
            self.rate_warnings.observe([], self._current_state()["endpoints"])

    def reset(self):
        with self.lock:
            self.hosts.clear()
            self.hidden_containers.clear()
            self.rate_warnings = RateWarnings()
            self.expected_warnings = ExpectedRateWarnings()
            self.ignored_warnings.clear()
            self.retired_nodes.clear()
