"""Human-readable listings and machine-readable snapshots of labeled containers."""

import argparse
from datetime import datetime
import fnmatch
import json
import math
import os
import socket
import sys
import time

from . import __version__
from .collect import collect, endpoints, topic_summary
from .docker import Docker, DockerError


def positive(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be a positive finite number")
    return number


def positive_int(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def parser():
    root = argparse.ArgumentParser(
        prog="pulse_docker", description="Inspect ros2_pulse rates in Docker containers. "
        "Reads containers labeled pulse_docker=/absolute/log/path; never starts or stops them.",
        epilog="Examples: pulse_docker topics --watch 5 | pulse_docker endpoints --domain 42 "
        "| pulse_docker snapshot > snapshot.json")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    for name, description in (
        ("containers", "List monitored containers, observed domains, and process counts"),
        ("processes", "List process instances, observed domains, and window freshness"),
        ("nodes", "List nodes within each process and their endpoint counts"),
        ("topics", "Summarize fresh publisher rates and individual subscriber rate ranges"),
        ("endpoints", "List each publisher and subscription separately"),
        ("snapshot", "Emit the complete source-preserving snapshot as JSON"),
        ("agent", "Continuously send host snapshots to the web server; retry outages"),
    ):
        command = commands.add_parser(name, help=description, description=description)
        command.add_argument("--socket", default=os.environ.get("DOCKER_HOST", "/var/run/docker.sock"),
                             help="Docker Unix socket (default: DOCKER_HOST or /var/run/docker.sock)")
        command.add_argument("--host-id", default=os.environ.get("PULSE_DOCKER_HOST_ID", socket.gethostname()),
                             help="Stable host name to attach to snapshots")
        command.add_argument("--container", action="append", default=[], metavar="NAME_OR_ID",
                             help="Select a container name or ID prefix; repeatable")
        command.add_argument("--timeout", type=positive, default=5.0, metavar="SECONDS",
                             help="Timeout for each Docker request (default: 5)")
        command.add_argument("--workers", type=positive_int, default=4,
                             help="Maximum simultaneous container readers (default: 4)")
        command.add_argument("--read-limit", type=positive_int, default=1048576, metavar="BYTES",
                             help="Maximum tail bytes read per process file (default: 1 MiB)")
        if name != "agent":
            command.add_argument("--watch", type=positive, metavar="SECONDS", help="Refresh repeatedly")
        command.add_argument("--json", action="store_true", help="Emit JSON status lines" if name == "agent" else "Emit JSON; watch emits JSON Lines")
        command.add_argument("--resources", action="store_true", default=os.environ.get("PULSE_DOCKER_RESOURCES")=="1",
                             help="Collect cached container CPU/memory counters every 10 seconds")
        if name in ("processes", "nodes", "topics", "endpoints"):
            command.add_argument("--domain", type=int, help="Filter the domain in Pulse JSON only")
        if name in ("nodes", "topics", "endpoints"):
            command.add_argument("--node", help="Node name or quoted glob")
            command.add_argument("--topic", help="Topic name or quoted glob")
        if name == "endpoints":
            command.add_argument("--side", choices=("pub", "recv"))
        if name == "agent":
            command.add_argument("--server", default=os.environ.get("PULSE_DOCKER_SERVER", "http://localhost:8080"),
                                 help="Web server URL (default: PULSE_DOCKER_SERVER or http://localhost:8080)")
            command.add_argument("--interval", type=positive, default=5.0, metavar="SECONDS")
            command.add_argument("--once", action="store_true", help="Send one snapshot and exit")
    return root


def view(snapshot, options):
    domain = getattr(options, "domain", None)
    rows = endpoints(snapshot, domain, getattr(options, "node", None), getattr(options, "topic", None))
    if options.command == "snapshot":
        return snapshot
    if options.command == "endpoints":
        return [r for r in rows if not options.side or r["side"] == options.side]
    if options.command == "topics":
        return topic_summary(rows)
    if options.command == "nodes":
        groups = {}
        if not options.topic:
            for container in snapshot["containers"]:
                for process in container["processes"]:
                    actual_domain = process["window"].get("domain_id")
                    if domain is not None and actual_domain != domain:
                        continue
                    for name in process["window"].get("nodes", []):
                        if options.node and not fnmatch.fnmatchcase(name, options.node):
                            continue
                        groups[process["source_id"], name] = {
                            "container": container["name"], "pid": process["pid"],
                            "source_id": process["source_id"], "domain_id": actual_domain,
                            "node": name, "status": process["status"],
                            "language": process.get("language", "unknown"),
                            "publishers": 0, "subscriptions": 0}
        for row in rows:
            key = row["source_id"], row["node"]
            group = groups.setdefault(key, {**{k: row[k] for k in
                ("container", "pid", "source_id", "domain_id", "node", "status")},
                "language": row.get("language", "unknown"), "publishers": 0, "subscriptions": 0})
            field = "publishers" if row["side"] == "pub" else "subscriptions"
            group[field] = group.get(field, 0) + 1
        return list(groups.values())
    if options.command == "processes":
        return [{"container": container["name"],
                 **{k: p[k] for k in ("pid", "start_ticks", "source_id", "comm", "status", "age_s")},
                 "domain_id": p["window"].get("domain_id"),
                 "language": p.get("language", "unknown"),
                 "cpu_percent": (p.get("resources") or {}).get("cpu_percent"),
                 "memory_mib": p["resources"]["memory_bytes"] / 1048576 if p.get("resources") else None,
                 "threads": (p.get("resources") or {}).get("threads"),
                 "process_state": (p.get("resources") or {}).get("state"),
                 "uptime_s": p.get("process_age_s"),
                 "nodes": sorted(set(p["window"].get("nodes", [])) |
                                 {e.get("node") for e in p["window"]["endpoints"] if e.get("node")}),
                 "endpoints": len(p["window"]["endpoints"])}
                for container in snapshot["containers"] for p in container["processes"]
                if domain is None or p["window"].get("domain_id") == domain]
    return [{"container": c["name"], "id": c["id"][:12], "service": c.get("service"),
             "state": c.get("state"), "pulse_dir": c.get("pulse_dir"),
             "domains": sorted({str(p["window"].get("domain_id", "?")) for p in c["processes"]}),
             "processes": len(c["processes"]), "errors": len(c["errors"]),
             "cpu_percent": c.get("resources", {}).get("cpu_percent"),
             "memory_mib": c.get("resources", {}).get("memory_bytes", 0)/1048576 if c.get("resources") else None}
            for c in snapshot["containers"]]


COLUMNS = {
    "containers": [("container", "CONTAINER"), ("id", "ID"), ("service", "SERVICE"),
                   ("state", "STATE"), ("pulse_dir", "LOG PATH"), ("domains", "DOMAINS"),
                   ("processes", "PROCS"), ("cpu_percent", "CPU %"), ("memory_mib", "MEM MiB"), ("errors", "ERRORS")],
    "processes": [("container", "CONTAINER"), ("pid", "PID"), ("language", "LANGUAGE"), ("domain_id", "DOMAIN"),
                  ("cpu_percent", "CPU %"), ("memory_mib", "RAM MiB"), ("threads", "THREADS"),
                  ("process_state", "STATE"), ("uptime_s", "UPTIME(s)"),
                  ("status", "STATUS"), ("age_s", "AGE(s)"), ("nodes", "NODES"),
                  ("endpoints", "ENDPOINTS")],
    "nodes": [("container", "CONTAINER"), ("pid", "PID"), ("language", "LANGUAGE"), ("domain_id", "DOMAIN"),
              ("node", "NODE"), ("publishers", "PUBS"), ("subscriptions", "SUBS"), ("status", "STATUS")],
    "topics": [("domain_id", "DOMAIN"), ("topic", "TOPIC"), ("publishers", "PUBS"),
               ("subscriptions", "SUBS"), ("pub_inter_hz", "PUB INTER Hz"),
               ("pub_intra_hz", "PUB INTRA Hz"), ("recv_inter_min_hz", "SUB INTER MIN"),
               ("recv_inter_max_hz", "SUB INTER MAX"), ("recv_intra_min_hz", "SUB INTRA MIN"),
               ("recv_intra_max_hz", "SUB INTRA MAX"), ("stale_endpoints", "STALE")],
    "endpoints": [("container", "CONTAINER"), ("pid", "PID"), ("language", "LANGUAGE"), ("domain_id", "DOMAIN"),
                  ("node", "NODE"), ("side", "SIDE"), ("id", "ID"), ("topic", "TOPIC"),
                  ("inter_hz", "INTER Hz"), ("intra_hz", "INTRA Hz"), ("status", "STATUS")],
}


def table(rows, columns):
    def cell(value):
        if value is None:
            return "—"
        if isinstance(value, float):
            return f"{value:.2f}"
        if isinstance(value, list):
            return ", ".join(cell(item) for item in value) or "—"
        # Container/topic names must not inject terminal control sequences.
        return "".join(c if c.isprintable() else "?" for c in str(value))
    values = [[heading for _, heading in columns]]
    values += [[cell(row.get(key)) for key, _ in columns] for row in rows]
    widths = [max(len(row[i]) for row in values) for i in range(len(columns))]
    return "\n".join("  ".join(value.ljust(widths[i]) for i, value in enumerate(row)).rstrip()
                     for row in values) + ("\n(no matching data)" if not rows else "")


def main(argv=None):
    options = parser().parse_args(argv)
    try:
        if options.command == "agent":
            from .agent import run
            return run(options)
        client = Docker(options.socket, options.timeout)
        from .resources import ResourceSampler
        resources = ResourceSampler() if options.resources else None
        process_cache = {}
        while True:
            started = time.monotonic()
            snapshot = collect(client, options.host_id, names=options.container,
                               workers=options.workers, read_limit=options.read_limit, resources=resources,
                               process_cache=process_cache)
            result = view(snapshot, options)
            if options.json or options.command == "snapshot":
                print(json.dumps(result, indent=None if options.watch else 2, allow_nan=False), flush=True)
            else:
                if options.watch:
                    if sys.stdout.isatty():
                        print("\033[2J\033[H", end="")
                    print(datetime.now().astimezone().isoformat(timespec="seconds"))
                print(table(result, COLUMNS[options.command]), flush=True)
            errors = [(c["name"], e) for c in snapshot["containers"] for e in c["errors"]]
            for name, error in errors:
                print(f"{name}: {error.get('file', '')} {error['error']}".strip(), file=sys.stderr)
            if not options.watch:
                return 1 if errors else 0
            time.sleep(max(0, options.watch - (time.monotonic() - started)))
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        return 0
    except (DockerError, ValueError, OSError) as exc:
        print(f"pulse_docker: {exc}", file=sys.stderr)
        return 2
