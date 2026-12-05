"""Executed inside each selected container using `python3 -c`; stdlib only.

Read bounded tails, not whole files. Output paths are explicit argv values, never
interpolated into a shell. No ROS imports, writes, or container lifecycle actions.
"""

import json
import math
import os
from pathlib import Path
import re
import sys
import time


def latest_window(path, limit):
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        position, data = size, b""
        while position > 0 and len(data) < limit:
            length = min(8192, position, limit - len(data))
            position -= length
            stream.seek(position)
            data = stream.read(length) + data
            eligible = data.partition(b"\n")[2] if position else data
            # Never accept an unfinished last line, even if its JSON happens to parse.
            complete = eligible.rsplit(b"\n", 1)[0] if b"\n" in eligible else b""
            for line in reversed(complete.splitlines()):
                try:
                    window = json.loads(line)
                    if not isinstance(window, dict):
                        continue
                    stamp = int(window["ts_ns"])
                    duration = float(window["window_s"])
                    if stamp <= 0 or not math.isfinite(duration) or duration <= 0:
                        continue
                    if not isinstance(window.get("endpoints"), list):
                        continue
                    return window
                except (ValueError, KeyError, TypeError, UnicodeDecodeError):
                    continue
    raise ValueError(f"No complete Pulse JSONL window within the last {limit} bytes")


def process_info(pid):
    text = Path(f"/proc/{pid}/stat").read_text()
    fields = text.rpartition(")")[2].split()
    ticks = int(fields[19])  # Field 22, after the parenthesized comm (field 2).
    uptime = float(Path("/proc/uptime").read_text().split()[0])
    age = max(0, uptime - ticks / os.sysconf("SC_CLK_TCK"))
    return {"start_ticks": ticks, "process_age_s": age,
            "comm": text.partition("(")[2].rpartition(")")[0],
            "running": fields[0] not in ("Z", "X")}


def read_directory(directory, limit=1024 * 1024, max_files=512):
    root = Path(directory)
    if not root.is_absolute() or not root.is_dir():
        raise ValueError(f"Pulse directory does not exist or is not absolute: {directory}")
    files = sorted(p for p in root.glob("topic_freq.*.log")
                   if re.fullmatch(r"topic_freq\.[0-9]+\.log", p.name))
    if len(files) > max_files:
        raise ValueError(f"More than {max_files} process files; clean old logs or raise the limit")
    processes, errors = [], []
    for path in files:
        try:
            if path.is_symlink():
                raise ValueError("Symbolic-link process logs are not supported")
            window = latest_window(path, limit)
            pid = int(path.name.split(".")[1])
            try:
                info = process_info(pid)
            except FileNotFoundError:
                info = {"start_ticks": None, "running": False, "comm": None}
            now = time.time_ns()
            raw_age = (now - int(window["ts_ns"])) / 1e9
            age = max(0.0, raw_age)
            if not info["running"]:
                status = "exited"
            elif raw_age > info["process_age_s"] + 1.0:
                status = "starting"  # An older process used this PID/file.
                window = {"ts_ns": window["ts_ns"], "window_s": window["window_s"],
                          "domain_id": None, "nodes": [], "endpoints": [], "partial": True}
            elif age > 2 * float(window["window_s"]) + 1.0:
                status = "stale"
            else:
                status = "live"
            processes.append({"pid": pid, "file": str(path), **info,
                              "status": status, "age_s": round(age, 3), "window": window})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append({"file": str(path), "error": str(exc)})
    return {"processes": processes, "errors": errors}


def main():
    try:
        result = read_directory(sys.argv[1], int(sys.argv[2]))
    except (OSError, ValueError, IndexError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, separators=(",", ":"), allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
