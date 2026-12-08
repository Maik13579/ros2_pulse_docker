"""Collect source-preserving snapshots and derive Hz-only views."""

from concurrent.futures import ThreadPoolExecutor
import fnmatch
import json
import math
from pathlib import Path
import re
import time

from .docker import DockerError


def environment_domain_id(environment):
    """Read an explicitly configured domain, following rcl's base-0 integer syntax."""
    raw = next((entry.partition("=")[2] for entry in environment or []
                if entry.startswith("ROS_DOMAIN_ID=")), None)
    if raw is None:
        return None
    raw = raw.strip(" \t\r\n\v\f")
    if not re.fullmatch(r"\+?(?:0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)", raw):
        return None
    unsigned = raw.removeprefix("+")
    base = 16 if unsigned.lower().startswith("0x") else 8 if unsigned.startswith("0") else 10
    try:
        value = int(unsigned, base)
    except ValueError:
        return None
    return value if value < 2**64 - 1 else None


def process_resources(process, previous, metadata):
    """Use independently sampled process counters; 100% CPU equals one core."""
    resources = process.get("resources")
    if resources is None:
        return
    total = resources.pop("cpu_seconds", None)
    sampled = resources.pop("sampled_at_s", None)
    resources["cpu_percent"] = None
    if total is None or sampled is None:
        return
    before = previous.get("_cpu") if previous.get("start_ticks") == process["start_ticks"] else None
    if before and sampled > before[1] and total >= before[0]:
        resources["cpu_percent"] = 100 * (total - before[0]) / (sampled - before[1])
    if metadata is not None:
        metadata["_cpu"] = [total, sampled]


def container_metadata(detail):
    config = detail["Config"]
    labels = config.get("Labels") or {}
    return {
        "id": detail["Id"], "name": detail["Name"].lstrip("/"),
        "image": config["Image"], "state": detail["State"]["Status"],
        "started_at": detail["State"]["StartedAt"],
        "project": labels.get("pulse_docker.project", labels.get("com.docker.compose.project")),
        "service": labels.get("pulse_docker.service", labels.get("com.docker.compose.service")),
        "replica": labels.get("com.docker.compose.container-number"),
        "pulse_dir": labels.get("pulse_docker"),
        "processes": [], "errors": [],
    }


def collect(client, host_id, *, names=(), workers=4, read_limit=1024 * 1024,
            metadata_only=False, resources=None, process_cache=None):
    candidates = [c for c in client.containers()
                  if not names or any(c["Id"].startswith(n) or
                     any(name.lstrip("/") == n for name in c["Names"]) for n in names)]
    reader = Path(__file__).with_name("reader.py").read_text()
    if process_cache is None:
        process_cache = {}

    def fetch(candidate):
        fallback = {"id": candidate["Id"], "name": candidate["Names"][0].lstrip("/"),
                    "processes": [], "errors": []}
        try:
            detail = client.inspect(candidate["Id"])
            container = container_metadata(detail)
            path = container["pulse_dir"]
            if not isinstance(path, str) or not path.startswith("/"):
                raise DockerError("pulse_docker label must contain an absolute directory path")
            if not metadata_only:
                # One short-lived reader for ALL process files in this container.
                cache_key = (host_id, container["id"], container["started_at"])
                previous = process_cache.get(cache_key, {})
                # CPU baselines stay in the agent, keeping the reader's argv bounded.
                reader_cache = {pid: {k: v for k, v in entry.items() if k != "_cpu"}
                                for pid, entry in previous.items()}
                result = json.loads(client.exec(container["id"],
                    ["python3", "-c", reader, path, str(read_limit),
                     json.dumps(reader_cache, separators=(",", ":"))]))
                metadata = result.pop("process_cache", {})
                fallback_domain = environment_domain_id(detail["Config"].get("Env"))
                for process in result["processes"]:
                    window = process["window"]
                    if window.get("domain_id") is None and fallback_domain is not None:
                        window["domain_id"] = fallback_domain
                        window["domain_id_source"] = "environment"
                    pid = str(process["pid"])
                    process_resources(process, previous.get(pid, {}), metadata.get(pid))
                process_cache[cache_key] = metadata
                container.update(result)
            if resources is not None:
                try:
                    container["resources"] = resources.sample(client, container["id"])
                except DockerError as exc:
                    container["errors"].append({"error": f"Resource statistics: {exc}"})
            for process in container["processes"]:
                process["source_id"] = "/".join(map(str, (
                    host_id, container["id"], container["started_at"],
                    process["pid"], process["start_ticks"])))
            return container
        except (DockerError, ValueError, KeyError, TypeError) as exc:
            target = locals().get("container", fallback)
            target["errors"].append({"error": str(exc)})
            return target

    with ThreadPoolExecutor(max_workers=workers) as pool:
        containers = sorted(pool.map(fetch, candidates), key=lambda c: c["name"])
    if resources is not None:
        resources.retain({c["id"] for c in containers})
    active = {(host_id, c["id"], c.get("started_at")) for c in containers}
    for key in list(process_cache):
        if key not in active:
            del process_cache[key]
    return {"schema_version": 1, "host_id": host_id,
            "collected_at_ns": str(time.time_ns()), "containers": containers}


def endpoints(snapshot, domain=None, node=None, topic=None):
    rows = []
    for container in snapshot["containers"]:
        for process in container["processes"]:
            window = process["window"]
            actual_domain = window.get("domain_id")
            if domain is not None and actual_domain != domain:
                continue
            for endpoint in window["endpoints"]:
                if not isinstance(endpoint, dict) or endpoint.get("side") not in ("pub", "recv"):
                    continue
                if not isinstance(endpoint.get("topic"), str):
                    continue
                if node and not fnmatch.fnmatchcase(endpoint.get("node") or "", node):
                    continue
                if topic and not fnmatch.fnmatchcase(endpoint["topic"], topic):
                    continue
                rates = [endpoint.get(key) for key in ("inter_hz", "intra_hz")]
                if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
                       not math.isfinite(v) or v < 0 for v in rates):
                    continue
                rows.append({
                    "host": snapshot["host_id"], "container": container["name"],
                    "container_id": container["id"], "pid": process["pid"],
                    "source_id": process["source_id"], "domain_id": actual_domain,
                    "language": process.get("language", "unknown"),
                    "node": endpoint.get("node"), "topic": endpoint["topic"],
                    "side": endpoint["side"], "id": endpoint.get("id"),
                    "inter_hz": rates[0], "intra_hz": rates[1],
                    "status": process["status"], "age_s": process["age_s"],
                    "ts_ns": window["ts_ns"], "window_s": window["window_s"],
                    "partial": window.get("partial", False),
                })
    return rows


def endpoint_hz(row):
    """Publish paths can overlap; subscription callback deliveries are disjoint."""
    if row["side"] == "pub":
        return max(row["inter_hz"], row["intra_hz"])
    return row["inter_hz"] + row["intra_hz"]


def topic_summary(rows):
    groups = {}
    for row in rows:
        # Unknown domains remain separate per process, rather than becoming domain 0.
        scope = row["source_id"] if row["domain_id"] is None else None
        key = (row["domain_id"], row["topic"], scope)
        if key not in groups:
            groups[key] = {"domain_id": key[0], "topic": key[1], "scope": scope,
                           "publishers": 0, "subscriptions": 0, "stale_endpoints": 0,
                           "pub_hz": None, "recv_min_hz": None, "recv_max_hz": None,
                           "pub_inter_hz": None, "pub_intra_hz": None,
                           "recv_inter_min_hz": None, "recv_inter_max_hz": None,
                           "recv_intra_min_hz": None, "recv_intra_max_hz": None}
        group = groups[key]
        if row["status"] != "live":
            group["stale_endpoints"] += 1
            continue
        if row["side"] == "pub":
            group["publishers"] += 1
            group["pub_hz"] = (group["pub_hz"] or 0) + endpoint_hz(row)
            for path in ("inter", "intra"):
                field = f"pub_{path}_hz"
                group[field] = (group[field] or 0) + row[f"{path}_hz"]
        else:
            group["subscriptions"] += 1
            rate = endpoint_hz(row)
            for kind, function in (("min", min), ("max", max)):
                field = f"recv_{kind}_hz"
                group[field] = rate if group[field] is None else function(group[field], rate)
            for path in ("inter", "intra"):
                for kind, function in (("min", min), ("max", max)):
                    field = f"recv_{path}_{kind}_hz"
                    value = row[f"{path}_hz"]
                    group[field] = value if group[field] is None else function(group[field], value)
    return sorted(groups.values(), key=lambda r: (str(r["domain_id"]), r["topic"], r["scope"] or ""))
