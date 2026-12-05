#!/usr/bin/env python3
"""Create/start new Pulse test containers. Never stop or remove existing containers."""

import argparse
import io
import json
import os
from pathlib import Path
import sys
import tarfile
from urllib.parse import quote, urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pulse_docker.docker import Docker, DockerError


def archive(library):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        directory = tarfile.TarInfo("pulse")
        directory.type = tarfile.DIRTYPE
        directory.mode = 0o755
        tar.addfile(directory)
        tar.add(library, arcname="opt/pulse-docker-test/libros2_pulse.so", recursive=False)
        tar.add(Path(__file__).with_name("runner.py"),
                arcname="opt/pulse-docker-test/runner.py", recursive=False)
        tar.add(Path(__file__).with_name("intra.launch.py"),
                arcname="opt/pulse-docker-test/intra.launch.py", recursive=False)
    return stream.getvalue()


def configurations(image, prefix, domain_a, domain_b):
    result = []
    for role, domain in (("publishers", domain_a), ("listeners", domain_a), ("isolated", domain_b)):
        result.append((f"{prefix}-{role}", {
            "Image": image, "User": "0", "Entrypoint": ["/bin/bash"],
            "Cmd": ["-c", "source /opt/ros/jazzy/setup.bash && "
                    f"exec python3 /opt/pulse-docker-test/runner.py {role}"],
            "Env": [f"ROS_DOMAIN_ID={domain}", "RMW_IMPLEMENTATION=rmw_fastrtps_cpp",
                    "ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET",
                    "ROS_TOPIC_STATS_OUTPUT_DIR=/pulse", "ROS_TOPIC_STATS_OUTPUT_FILE=",
                    "ROS_TOPIC_STATS_FORMAT=jsonl", "ROS_TOPIC_STATISTICS_PUBLISH_PERIOD=5.0",
                    "ROS_TOPIC_STATS_JITTER=0", "ROS_TOPIC_STATS_EXPECTED=",
                    "ROS_PULSE_EMIT_IDLE=1", "ROS_TOPIC_STATS_MAX_BYTES=1048576",
                    "LD_PRELOAD=/opt/pulse-docker-test/libros2_pulse.so"],
            "Labels": {"pulse_docker": "/pulse", "pulse_docker.test": prefix,
                       "pulse_docker.service": role},
            "HostConfig": {"NetworkMode": prefix, "Init": True,
                           "RestartPolicy": {"Name": "no"},
                           "LogConfig": {"Type": "json-file", "Config": {"max-size": "1m", "max-file": "1"}}},
        }))
    return result


def start(client, options):
    library = Path(options.pulse_library).expanduser().resolve()
    if not library.is_file():
        raise ValueError(f"Pulse shared library not found: {library}. Use --pulse-library PATH.")
    if options.domain_a == options.domain_b:
        raise ValueError("Choose two different ROS domain IDs")
    if not options.name_prefix or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
                                     for c in options.name_prefix):
        raise ValueError("Use a nonempty name prefix containing letters, digits, _, . or -")
    image = client.request("GET", f"/images/{quote(options.image, safe='')}/json")
    if "ROS_DISTRO=jazzy" not in (image.get("Config", {}).get("Env") or []):
        raise ValueError("The selected local image must declare ROS_DISTRO=jazzy")
    specs = configurations(options.image, options.name_prefix, options.domain_a, options.domain_b)
    if getattr(options, "only_intra", False):
        name, config = configurations(options.image, options.name_prefix, options.domain_a, options.domain_b)[0]
        config["Cmd"] = ["-c", "source /opt/ros/jazzy/setup.bash && "
                         "exec ros2 launch /opt/pulse-docker-test/intra.launch.py"]
        config["Labels"]["pulse_docker.service"] = "intra"
        specs = [(f"{options.name_prefix}-intra", config)]
    existing = client.request("GET", "/containers/json?all=true")
    names = {name.lstrip("/") for container in existing for name in container["Names"]}
    collisions = names.intersection(name for name, _ in specs)
    if collisions:
        raise ValueError("Refusing to alter existing containers: " + ", ".join(sorted(collisions)))
    payload = archive(library)
    networks = client.request("GET", "/networks?" + urlencode({
        "filters": json.dumps({"name": [options.name_prefix]})}))
    network = next((n for n in networks if n["Name"] == options.name_prefix), None)
    if network and (network.get("Labels") or {}).get("pulse_docker.test") != options.name_prefix:
        raise ValueError("A network with this name already exists and is not owned by this fixture")
    if not network:
        client.request("POST", "/networks/create", {"Name": options.name_prefix, "Driver": "bridge",
                       "Labels": {"pulse_docker.test": options.name_prefix}})
    for name, config in specs:
        container = client.request("POST", "/containers/create?" + urlencode({"name": name}), config)
        cid = container["Id"]
        print(f"Created {name} ({cid[:12]})", flush=True)
        client.request("PUT", f"/containers/{cid}/archive?path=/", data=payload)
        client.request("POST", f"/containers/{cid}/start")
        print(f"Started {name}", flush=True)
    print(f"\n{len(specs)} new container(s) started. No automatic stop/remove is performed.")
    print("Fetch: python3 -m pulse_docker endpoints --watch 5")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
        epilog="Requires a local Jazzy image with rclpy/std_msgs and a compatible prebuilt Pulse .so. "
               "The --only-intra mode also needs composition, launch_ros and rclcpp_components. "
               "No image pulls, mounts, dependency installs, stops, or removals are performed.")
    parser.add_argument("--socket", default=os.environ.get("DOCKER_HOST", "/var/run/docker.sock"))
    parser.add_argument("--image", default="ros:jazzy-ros-base", help="Existing local Jazzy image")
    parser.add_argument("--pulse-library", default=os.environ.get("PULSE_LIBRARY",
        str(Path(__file__).resolve().parents[3] / "install/ros2_pulse/lib/libros2_pulse.so")))
    parser.add_argument("--name-prefix", default="pulse-docker-test")
    parser.add_argument("--only-intra", action="store_true", help="Start one additional C++ composition container only")
    parser.add_argument("--domain-a", type=int, choices=range(0, 102), default=42, metavar="0..101")
    parser.add_argument("--domain-b", type=int, choices=range(0, 102), default=43, metavar="0..101")
    options = parser.parse_args(argv)
    try:
        start(Docker(options.socket, timeout=30), options)
    except (DockerError, ValueError, OSError) as exc:
        print(f"Fixture setup failed: {exc}\nAny containers already created are left untouched.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
