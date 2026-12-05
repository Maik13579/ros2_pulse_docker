"""Small Docker Engine client over a local Unix socket (Python standard library)."""

import http.client
import json
import socket
import struct
from urllib.parse import quote, urlencode


class DockerError(RuntimeError):
    pass


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def demultiplex(data):
    """Decode Docker's non-TTY stdout/stderr frames; reject torn output."""
    streams = {1: bytearray(), 2: bytearray()}
    offset = 0
    while offset < len(data):
        if len(data) - offset < 8:
            raise DockerError("Incomplete Docker exec frame header")
        stream, size = struct.unpack(">BxxxI", data[offset:offset + 8])
        offset += 8
        if stream not in streams or offset + size > len(data):
            raise DockerError("Invalid or incomplete Docker exec frame")
        streams[stream].extend(data[offset:offset + size])
        offset += size
    return bytes(streams[1]), bytes(streams[2])


class Docker:
    def __init__(self, socket_path="/var/run/docker.sock", timeout=5.0):
        if socket_path.startswith("unix://"):
            socket_path = socket_path[7:]
        if "://" in socket_path or not socket_path.startswith("/"):
            raise DockerError("Use an absolute local Docker socket path or unix:// URL")
        self.socket_path = socket_path
        self.timeout = timeout
        self.prefix = ""
        version = self.request("GET", "/version")
        # All operations used here exist in 1.41; negotiate with the actual daemon.
        chosen = min((1, 41), tuple(map(int, version["ApiVersion"].split("."))))
        if chosen < tuple(map(int, version["MinAPIVersion"].split("."))):
            chosen = tuple(map(int, version["MinAPIVersion"].split(".")))
        self.prefix = "/v" + ".".join(map(str, chosen))

    def request(self, method, path, payload=None, *, data=None, raw=False):
        headers = {"Connection": "close"}
        if payload is not None:
            data = json.dumps(payload).encode()
            headers["Content-Type"] = "application/json"
        elif data is not None:
            headers["Content-Type"] = "application/x-tar"
        connection = UnixConnection(self.socket_path, self.timeout)
        try:
            connection.request(method, self.prefix + path, body=data, headers=headers)
            response = connection.getresponse()
            body = response.read(64 * 1024 * 1024 + 1)
            if len(body) > 64 * 1024 * 1024:
                raise DockerError("Docker response exceeded the 64 MiB limit")
            if response.status >= 400:
                try:
                    message = json.loads(body).get("message", "Docker request failed")
                except (ValueError, AttributeError):
                    message = body.decode(errors="replace")[:300]
                raise DockerError(f"Docker HTTP {response.status}: {message}")
            return body if raw else json.loads(body) if body else None
        except (OSError, http.client.HTTPException) as exc:
            raise DockerError(f"Docker socket {self.socket_path}: {exc}") from exc
        finally:
            connection.close()

    def containers(self, label="pulse_docker"):
        query = urlencode({"filters": json.dumps({"label": [label]})})
        return self.request("GET", "/containers/json?" + query)

    def inspect(self, container_id):
        return self.request("GET", f"/containers/{quote(container_id, safe='')}/json")

    def exec(self, container_id, command):
        created = self.request("POST", f"/containers/{container_id}/exec", {
            "AttachStdout": True, "AttachStderr": True, "Tty": False,
            "Cmd": command, "Env": ["LD_PRELOAD="], "WorkingDir": "/",
        })
        exec_id = created["Id"]
        output = self.request("POST", f"/exec/{exec_id}/start",
                              {"Detach": False, "Tty": False}, raw=True)
        stdout, stderr = demultiplex(output)
        result = self.request("GET", f"/exec/{exec_id}/json")
        if result.get("Running") or result.get("ExitCode") != 0:
            message = stderr.decode(errors="replace").strip()[:500]
            raise DockerError(f"Container reader failed: {message or result.get('ExitCode')}")
        return stdout
