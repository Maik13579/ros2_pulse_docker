"""Synthetic ROS traffic for the disposable Jazzy fixture, not the collector."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


ROLES = {
    "publishers": [
        [{"name": "talker_fast", "hz": 20}],
        [{"name": "talker_slow", "hz": 10}],
    ],
    "listeners": [
        [{"name": "listener_a", "subscriptions": 2},
         {"name": "listener_b", "subscriptions": 1}],
        [{"name": "listener_solo", "subscriptions": 1}],
    ],
    "isolated": [
        [{"name": "talker_fast", "hz": 7}],
        [{"name": "listener_a", "subscriptions": 1},
         {"name": "listener_b", "subscriptions": 1}],
    ],
}


def worker(specifications):
    import rclpy
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.node import Node
    from std_msgs.msg import String

    rclpy.init()
    executor = SingleThreadedExecutor()
    nodes = []
    for spec in specifications:
        node = Node(spec["name"], namespace="/pulse_demo")
        nodes.append(node)
        if "hz" in spec:
            publisher = node.create_publisher(String, "/pulse_demo/chatter", 10)
            node.create_timer(1 / spec["hz"], lambda publisher=publisher:
                              publisher.publish(String(data=f"hello from PID {os.getpid()}")))
        for _ in range(spec.get("subscriptions", 0)):
            node.create_subscription(String, "/pulse_demo/chatter", lambda message: None, 10)
        executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        executor.shutdown()
        for node in nodes:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


def supervise(role):
    children = [subprocess.Popen([sys.executable, __file__, "worker", json.dumps(spec)])
                for spec in ROLES[role]]
    stopped = False

    def request_shutdown(signum, frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGTERM, request_shutdown)
    signal.signal(signal.SIGINT, request_shutdown)
    print(f"Pulse fixture: {role}, domain {os.environ['ROS_DOMAIN_ID']}, PIDs "
          f"{[child.pid for child in children]}", flush=True)
    result = 0
    try:
        while not stopped:
            failed = next((child.returncode for child in children if child.poll() is not None), None)
            if failed is not None:
                result = failed or 1
                break
            time.sleep(0.25)
    finally:
        for child in children:
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
        for child in children:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    return result


if __name__ == "__main__":
    Path("/pulse").mkdir(exist_ok=True)
    if sys.argv[1] == "worker":
        worker(json.loads(sys.argv[2]))
    else:
        raise SystemExit(supervise(sys.argv[1]))
