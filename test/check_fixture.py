#!/usr/bin/env python3
"""Read-only integration check against the three running fixture containers."""

import argparse
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pulse_docker.collect import collect, endpoints, topic_summary
from pulse_docker.docker import Docker, DockerError


def check(snapshot, domain_a, domain_b):
    assert len(snapshot["containers"]) == 3, "Expected exactly three fixture containers"
    assert not any(c["errors"] for c in snapshot["containers"]), "Some container reads failed"
    assert sum(len(c["processes"]) for c in snapshot["containers"]) == 6, "Expected six ROS processes"
    rows = endpoints(snapshot)
    assert len(rows) == 9, f"Expected nine endpoints, got {len(rows)}"
    assert all(r["status"] == "live" for r in rows), "Some process windows are stale"
    assert len({(r["source_id"], r["id"]) for r in rows}) == 9, "Endpoint identity collision"
    groups = {r["domain_id"]: r for r in topic_summary(rows)}
    assert set(groups) == {domain_a, domain_b}, "Domains were lost or merged"
    for domain, rate, publishers, subscriptions in (
            (domain_a, 30, 2, 4), (domain_b, 7, 1, 2)):
        group = groups[domain]
        assert group["publishers"] == publishers, f"Wrong publisher count in domain {domain}"
        assert group["subscriptions"] == subscriptions, f"Wrong subscription count in domain {domain}"
        assert abs(group["pub_inter_hz"] - rate) < 1, f"Wrong publish rate in domain {domain}"
        for row in rows:
            if row["domain_id"] == domain and row["side"] == "recv":
                assert abs(row["inter_hz"] - rate) < 1, f"Wrong individual receive rate: {row}"
    repeated = [r for r in rows if r["domain_id"] == domain_a and r["node"] == "/pulse_demo/listener_a"]
    assert len(repeated) == 2 and repeated[0]["id"] != repeated[1]["id"], "Same-node subscriptions merged"
    return rows, list(groups.values())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", default=os.environ.get("DOCKER_HOST", "/var/run/docker.sock"))
    parser.add_argument("--name-prefix", default="pulse-docker-test")
    parser.add_argument("--domain-a", type=int, default=42)
    parser.add_argument("--domain-b", type=int, default=43)
    parser.add_argument("--wait", type=float, default=30, help="Maximum startup grace in seconds")
    parser.add_argument("--include-intra", action="store_true", help="Also verify the additional C++ composition container")
    options = parser.parse_args(argv)
    names = [f"{options.name_prefix}-{role}" for role in ("publishers", "listeners", "isolated")]
    if options.include_intra:
        names.append(f"{options.name_prefix}-intra")
    try:
        client = Docker(options.socket)
        deadline = time.monotonic() + options.wait
        while True:
            start = time.perf_counter()
            cpu = time.process_time()
            snapshot = collect(client, "fixture-host", names=names)
            elapsed = time.perf_counter() - start
            cpu = time.process_time() - cpu
            try:
                base = dict(snapshot, containers=[c for c in snapshot["containers"] if not c["name"].endswith("-intra")])
                rows, topics = check(base, options.domain_a, options.domain_b)
                if options.include_intra:
                    intra = [r for r in endpoints(snapshot) if r["container"].endswith("-intra")]
                    assert len(intra) == 3, "Expected one composed publisher and two subscriptions"
                    assert len({r["source_id"] for r in intra}) == 1, "Components must share one process"
                    assert all(r["status"] == "live" and abs(r["intra_hz"]-1)<0.2 and r["inter_hz"]==0 for r in intra), "Expected 1 Hz intra-process traffic"
                    rows, topics = endpoints(snapshot), topic_summary(endpoints(snapshot))
                break
            except AssertionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(1)
        print(json.dumps({"result": "passed", "containers": len(snapshot["containers"]),
                          "processes": sum(len(c["processes"]) for c in snapshot["containers"]),
                          "endpoints": len(rows), "topics": topics,
                          "fetch_elapsed_ms": round(elapsed * 1000, 2),
                          "collector_cpu_ms": round(cpu * 1000, 2)}, indent=2))
        return 0
    except (DockerError, AssertionError, OSError) as exc:
        print(f"Fixture check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
