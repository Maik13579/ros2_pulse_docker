import argparse
import unittest

from pulse_docker.docker import DockerError
from test.start_containers import configurations, start


class FixtureTests(unittest.TestCase):
    def test_exactly_three_labeled_containers_in_two_domains(self):
        configs = configurations("image", "test", 42, 43)
        self.assertEqual(len(configs), 3)
        self.assertEqual([c["Env"][0] for _, c in configs],
                         ["ROS_DOMAIN_ID=42", "ROS_DOMAIN_ID=42", "ROS_DOMAIN_ID=43"])
        self.assertTrue(all(c["Labels"]["pulse_docker"] == "/pulse" for _, c in configs))
        self.assertTrue(all("Binds" not in c["HostConfig"] for _, c in configs))

    def test_existing_container_is_never_started_stopped_or_removed(self):
        class ExistingDocker:
            def request(self, method, path, *args, **kwargs):
                if method != "GET":
                    raise AssertionError("must not mutate existing resources")
                if path.startswith("/images/"):
                    return {"Config": {"Env": ["ROS_DISTRO=jazzy"]}}
                return [{"Names": ["/test-publishers"]}]
        options = argparse.Namespace(pulse_library=__file__, image="image", name_prefix="test",
                                     domain_a=42, domain_b=43)
        with self.assertRaisesRegex(ValueError, "Refusing to alter"):
            start(ExistingDocker(), options)


if __name__ == "__main__":
    unittest.main()
