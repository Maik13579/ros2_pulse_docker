"""Cached Docker cgroup counters; CPU follows Docker's multi-core percentage."""

import time


class ResourceSampler:
    def __init__(self, interval=10.0, clock=time.monotonic):
        self.interval, self.clock = interval, clock
        self.samples = {}

    def sample(self, client, container_id):
        now = self.clock()
        previous = self.samples.get(container_id)
        if previous and now - previous["at"] < self.interval:
            return dict(previous["result"], age_s=round(now - previous["at"], 2))
        stats = client.request("GET", f"/containers/{container_id}/stats?stream=false&one-shot=true")
        cpu = stats.get("cpu_stats", {})
        before = previous["cpu"] if previous else stats.get("precpu_stats", {})
        total = cpu.get("cpu_usage", {}).get("total_usage", 0)
        system = cpu.get("system_cpu_usage", 0)
        if not before.get("system_cpu_usage"):
            before = {}
        cpu_delta = total - before.get("cpu_usage", {}).get("total_usage", total)
        system_delta = system - before.get("system_cpu_usage", system)
        count = cpu.get("online_cpus") or len(cpu.get("cpu_usage", {}).get("percpu_usage", [])) or 1
        percent = cpu_delta / system_delta * count * 100 if system_delta > 0 and cpu_delta >= 0 else None
        memory = stats.get("memory_stats", {})
        cache = memory.get("stats", {}).get("inactive_file",
                memory.get("stats", {}).get("total_inactive_file", 0))
        usage = max(0, memory.get("usage", 0) - cache)
        limit = memory.get("limit", 0)
        result = {"cpu_percent": percent, "memory_bytes": usage, "memory_limit_bytes": limit,
                  "memory_percent": usage / limit * 100 if limit else None, "age_s": 0.0}
        self.samples[container_id] = {"at": now, "cpu": cpu, "result": result}
        return result

    def retain(self, container_ids):
        self.samples = {key: value for key, value in self.samples.items() if key in container_ids}
