import subprocess
import unittest
from unittest.mock import Mock, patch

from pulse_web.robot import main, stop_children


class RobotTests(unittest.TestCase):
    def run_robot(self, processes, stopped):
        with patch("pulse_web.robot.subprocess.Popen", side_effect=processes) as launch, \
             patch("pulse_web.robot.threading.Event") as event, \
             patch("pulse_web.robot.signal.signal"), patch("sys.stderr"):
            event.return_value.wait.return_value = stopped
            result = main(["--resources"])
        return result, launch

    def test_runs_both_services_with_resources_and_stops_together(self):
        web, agent = Mock(), Mock()
        web.poll.return_value = agent.poll.return_value = None
        result, launch = self.run_robot([web, agent], True)
        self.assertEqual(result, 0)
        self.assertIn("pulse_web", launch.call_args_list[0].args[0])
        self.assertIn("--resources", launch.call_args_list[1].args[0])
        self.assertIn("http://127.0.0.1:8080", launch.call_args_list[1].args[0])
        web.terminate.assert_called_once()
        agent.terminate.assert_called_once()

    def test_child_failure_stops_the_other_service(self):
        web, agent = Mock(), Mock()
        web.poll.return_value, web.returncode = 7, 7
        agent.poll.return_value = None
        result, _ = self.run_robot([web, agent], False)
        self.assertEqual(result, 1)
        agent.terminate.assert_called_once()

    def test_launch_failure_cleans_up_started_service(self):
        web = Mock()
        web.poll.return_value = None
        result, _ = self.run_robot([web, OSError("cannot launch agent")], False)
        self.assertEqual(result, 1)
        web.terminate.assert_called_once()

    def test_unresponsive_child_is_killed_after_grace_period(self):
        child = Mock()
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired("child", 3), 0]
        stop_children([("agent", child)])
        child.kill.assert_called_once()
