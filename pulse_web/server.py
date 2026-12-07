"""Serve the dashboard and accept HTTP snapshots from host agents."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
from urllib.parse import parse_qs, unquote, urlsplit

from .store import SnapshotStore
from .rate_config import ConfigConflict, DEFAULT_PATH, ExpectedRatesFile


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, store=None):
        self.store = store or SnapshotStore()
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_message(self, format, *args):
        pass  # Repeated browser polls and heartbeats need no access-log stream.

    def reply(self, status, value, content_type="application/json"):
        body = value if isinstance(value, bytes) else json.dumps(value, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/healthz":
            self.reply(200, {"status": "ok"})
        elif path == "/api/v1/expected-rates":
            self.reply(200, self.server.store.expected_config())
        elif path == "/api/v1/state":
            try:
                query = parse_qs(urlsplit(self.path).query)
                self.reply(200, self.server.store.state(
                    query.get("warning_percent", [10])[0], query.get("error_percent", [30])[0]))
            except ValueError as exc:
                self.reply(400, {"error": str(exc)})
        elif path in ("/", "/app.js", "/expected-rates.js", "/style.css", "/graphs.js", "/layout-worker.js", "/viz-global.js", "/favicon.svg"):
            filename = "index.html" if path == "/" else path[1:]
            content_type = ("text/html; charset=utf-8" if path == "/" else
                            "image/svg+xml" if path.endswith(".svg") else
                            "text/css; charset=utf-8" if path.endswith(".css") else "text/javascript; charset=utf-8")
            self.reply(200, Path(__file__).with_name("static").joinpath(filename).read_bytes(), content_type)
        else:
            self.reply(404, {"error": "Not found"})

    def do_POST(self):
        path = urlsplit(self.path).path
        if path not in ("/api/v1/snapshots", "/api/v1/warnings/ignore", "/api/v1/expected-rates"):
            self.close_connection = True
            self.reply(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8 * 1024 * 1024:
                self.close_connection = True
                self.reply(413, {"error": "Expected a JSON body up to 8 MiB"})
                return
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete request body")
            def reject_constant(value):
                raise ValueError(f"Invalid JSON constant: {value}")
            snapshot = json.loads(body, parse_constant=reject_constant)
            if path == "/api/v1/expected-rates":
                self.reply(200, self.server.store.save_expected_config(snapshot))
            elif path == "/api/v1/warnings/ignore":
                self.server.store.ignore_warning(snapshot.get("key") if isinstance(snapshot, dict) else None)
                self.reply(200, {"ignored": True})
            else:
                accepted = self.server.store.put(snapshot)
                self.reply(202, {"accepted": accepted})
        except ConfigConflict as exc:
            self.reply(409, {"error": str(exc)})
        except OSError as exc:
            self.reply(500, {"error": f"Could not save expected rates: {exc}"})
        except (ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
            self.reply(400, {"error": str(exc)})

    def do_DELETE(self):
        path = urlsplit(self.path).path
        try:
            if path == "/api/v1/state":
                self.server.store.reset()
            elif path.startswith("/api/v1/warnings/ignored/"):
                self.server.store.restore_warning(path.rsplit("/", 1)[1])
            else:
                pieces = path.split("/")
                if len(pieces) == 5 and pieces[1:4] == ["api", "v1", "hosts"]:
                    self.server.store.remove_host(unquote(pieces[4]))
                elif len(pieces) == 7 and pieces[1:4] == ["api", "v1", "hosts"] and pieces[5] == "containers":
                    self.server.store.remove_container(unquote(pieces[4]), unquote(pieces[6]))
                else:
                    self.reply(404, {"error": "Not found"})
                    return
            self.reply(200, {"removed": True})
        except KeyError:
            self.reply(404, {"error": "Source not found"})
        except ValueError as exc:
            self.reply(409, {"error": str(exc)})


def main(argv=None):
    parser = argparse.ArgumentParser(description="Pulse Docker web dashboard and snapshot server")
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--expected-rates", default=os.environ.get("PULSE_EXPECTED_RATES_FILE", str(DEFAULT_PATH)),
                        help="Writable expected_rates.yaml path")
    options = parser.parse_args(argv)
    try:
        server = Server((options.bind, options.port), SnapshotStore(expected_rates=ExpectedRatesFile(options.expected_rates)))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"pulse-web: {exc}\n")
    def terminate(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    print(f"Pulse Docker dashboard listening on http://{options.bind}:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
