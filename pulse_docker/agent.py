"""Periodic collection and HTTP delivery with bounded state and recovery."""

import json
import sys
import time
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
import uuid

from .collect import collect
from .docker import Docker, DockerError
from .resources import ResourceSampler


def destination(server):
    parts = urlsplit(server)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise ValueError("--server must be an HTTP server URL, such as http://monitor:8080")
    return server.rstrip("/") + "/api/v1/snapshots"


def send_snapshot(url, snapshot, timeout):
    data = json.dumps(snapshot, separators=(",", ":"), allow_nan=False).encode()
    request = Request(url, data, {"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=timeout) as response:
        if response.status != 202:
            raise ValueError(f"Snapshot server returned HTTP {response.status}")
        response.read(4096)


def run(options):
    url = destination(options.server)
    session = uuid.uuid4().hex
    sequence, client = 0, None
    previous_message, logged_at = None, float("-inf")
    resources = ResourceSampler() if options.resources else None
    process_cache = {}
    while True:
        started = time.monotonic()
        sequence += 1
        failed = False
        try:
            if client is None:
                client = Docker(options.socket, options.timeout)
            snapshot = collect(client, options.host_id, names=options.container,
                               workers=options.workers, read_limit=options.read_limit, resources=resources,
                               process_cache=process_cache)
        except (DockerError, OSError, ValueError) as exc:
            client = None
            snapshot = {"schema_version": 1, "host_id": options.host_id,
                        "collected_at_ns": str(time.time_ns()), "containers": [],
                        "collection_error": str(exc)}
            failed = True
        snapshot.update(agent_session=session, sequence=sequence, interval_s=options.interval)
        try:
            send_snapshot(url, snapshot, options.timeout)
            errors = sum(len(c["errors"]) for c in snapshot["containers"])
            failed = failed or bool(errors)
            state = (f"Docker unavailable: {snapshot['collection_error']}" if snapshot.get("collection_error")
                     else f"Sending {len(snapshot['containers'])} containers to {options.server}"
                          + (f" ({errors} read errors)" if errors else ""))
        except (URLError, OSError, ValueError) as exc:
            failed = True
            state = f"Server unavailable: {exc}; retrying in {options.interval:g}s"
        now = time.monotonic()
        if options.json:
            print(json.dumps({"host_id": options.host_id, "sequence": sequence,
                              "ok": not failed, "message": state}), flush=True)
        elif state != previous_message or now - logged_at >= 60:
            print(f"pulse_docker agent [{options.host_id}]: {state}",
                  file=sys.stderr if failed else sys.stdout, flush=True)
        if state != previous_message or now - logged_at >= 60:
            logged_at = now
        previous_message = state
        if options.once:
            return 1 if failed else 0
        time.sleep(max(0, options.interval - (time.monotonic() - started)))
