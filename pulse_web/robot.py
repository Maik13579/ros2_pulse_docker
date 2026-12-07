"""Run the dashboard and local Docker agent together in one container."""

import argparse
import signal
import subprocess
import sys
import threading
import time


def stop_children(children):
    for _, child in children:
        if child.poll() is None:
            try:
                child.terminate()
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 3
    for _, child in children:
        try:
            child.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run the Pulse dashboard and Docker agent")
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--resources", action="store_true")
    options = parser.parse_args(argv)
    address = "127.0.0.1" if options.bind == "0.0.0.0" else options.bind
    commands = [
        ("web", [sys.executable, "-m", "pulse_web", "--bind", options.bind, "--port", str(options.port)]),
        ("agent", [sys.executable, "-m", "pulse_docker", "agent", "--server", f"http://{address}:{options.port}"]
         + (["--resources"] if options.resources else [])),
    ]
    stopped = threading.Event()
    previous = {sig: signal.signal(sig, lambda *_: stopped.set()) for sig in (signal.SIGTERM, signal.SIGINT)}
    children = []
    try:
        for name, command in commands:
            children.append((name, subprocess.Popen(command)))
        while not stopped.wait(0.5):
            for name, child in children:
                if child.poll() is not None:
                    print(f"pulse robot: {name} exited with status {child.returncode}", file=sys.stderr, flush=True)
                    return 1
        return 0
    except OSError as exc:
        print(f"pulse robot: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        stop_children(children)
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    raise SystemExit(main())
