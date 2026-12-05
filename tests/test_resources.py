import unittest

from pulse_docker.resources import ResourceSampler


class ResourceTests(unittest.TestCase):
    def test_cpu_uses_deltas_and_memory_excludes_inactive_file_cache(self):
        class Client:
            calls = 0
            def request(self, method, path):
                self.calls += 1
                return {"cpu_stats": {"cpu_usage": {"total_usage": 100 * self.calls},
                                      "system_cpu_usage": 1000 * self.calls, "online_cpus": 4},
                        "memory_stats": {"usage": 1000, "limit": 2000, "stats": {"inactive_file": 200}}}
        now = [0]
        sampler = ResourceSampler(clock=lambda: now[0])
        client = Client()
        first = sampler.sample(client, "id")
        self.assertIsNone(first["cpu_percent"])
        self.assertEqual(first["memory_bytes"], 800)
        now[0] = 5
        self.assertEqual(sampler.sample(client, "id")["age_s"], 5)
        self.assertEqual(client.calls, 1)
        now[0] = 10
        second = sampler.sample(client, "id")
        self.assertEqual(second["cpu_percent"], 40)
        self.assertEqual(second["memory_percent"], 40)
        sampler.retain(set())
        self.assertEqual(sampler.samples, {})


if __name__ == "__main__":
    unittest.main()
