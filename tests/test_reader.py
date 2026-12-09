import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from pulse_docker.reader import latest_window, read_directory


def window(stamp=None):
    return {"ts_ns": str(stamp or time.time_ns()), "window_s": 5.0,
            "topics": [], "nodes": [], "warns": [], "endpoints": []}


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / f"topic_freq.{os.getpid()}.log"

    def write(self, records):
        self.path.write_bytes(records)

    def test_incomplete_and_malformed_tail_do_not_replace_last_complete_window(self):
        good = window()
        self.write((json.dumps(good) + '\n{"bad":true}\n{"ts_ns":').encode())
        self.assertEqual(latest_window(self.path, 1048576), good)

    def test_even_valid_json_without_newline_is_unfinished(self):
        self.write(json.dumps(window()).encode())
        with self.assertRaisesRegex(ValueError, "No complete"):
            latest_window(self.path, 1048576)

    def test_large_backlog_only_needs_a_bounded_tail(self):
        good = window()
        self.write(b"old\n" * 100000 + (json.dumps(good) + "\n").encode())
        self.assertEqual(latest_window(self.path, 1024), good)

    def test_record_larger_than_limit_is_reported_instead_of_truncated(self):
        good = window()
        good["nodes"] = ["x" * 4000]
        self.write((json.dumps(good) + "\n").encode())
        self.assertEqual(len(read_directory(self.root, 512)["errors"]), 1)

    def test_live_process_identity_comes_from_proc(self):
        # Use the PID visible through this proc mount, including nested test namespaces.
        pid = int(Path("/proc/self/stat").read_text().partition(" ")[0])
        self.path = self.root / f"topic_freq.{pid}.log"
        self.write((json.dumps(window()) + "\n").encode())
        process = read_directory(self.root)["processes"][0]
        self.assertEqual(process["pid"], pid)
        self.assertGreater(process["start_ticks"], 0)
        self.assertEqual(process["status"], "live")

    def test_repeated_old_record_stays_stale(self):
        good = window(time.time_ns() - 30_000_000_000)
        self.write((json.dumps(good) + "\n").encode())
        with patch("pulse_docker.reader.process_info", return_value={
                "running": True, "process_age_s": 100, "start_ticks": 10, "comm": "node"}):
            for _ in range(2):
                self.assertEqual(read_directory(self.root)["processes"][0]["status"], "stale")

    def test_pid_reuse_does_not_make_previous_process_data_live(self):
        old = window(time.time_ns() - 3_000_000_000)
        old.update(domain_id=99, nodes=["/old"], endpoints=[{"node": "/old", "topic": "/scan"}])
        self.write((json.dumps(old) + "\n").encode())
        with patch("pulse_docker.reader.process_info", return_value={
                "running": True, "process_age_s": 0.1, "start_ticks": 99, "comm": "new-node"}):
            process = read_directory(self.root)["processes"][0]
            self.assertEqual(process["status"], "starting")
            self.assertEqual(process["window"]["nodes"], [])
            self.assertEqual(process["window"]["endpoints"], [])
            self.assertIsNone(process["window"]["domain_id"])
        current = window()
        current.update(domain_id=42, nodes=["/new"])
        self.write((json.dumps(current) + "\n").encode())
        with patch("pulse_docker.reader.process_info", return_value={
                "running": True, "process_age_s": 1, "start_ticks": 99, "comm": "new-node"}):
            process = read_directory(self.root)["processes"][0]
            self.assertEqual(process["status"], "live")
            self.assertEqual(process["window"]["nodes"], ["/new"])

    def test_missing_process_is_exited(self):
        self.write((json.dumps(window()) + "\n").encode())
        with patch("pulse_docker.reader.process_info", side_effect=FileNotFoundError):
            self.assertEqual(read_directory(self.root)["processes"][0]["status"], "exited")

    def test_rotated_logs_and_other_files_are_not_processes(self):
        (self.root / "topic_freq.123.log.1").write_text("bad\n")
        (self.root / "topic_freq.bad.log").write_text("bad\n")
        self.assertEqual(read_directory(self.root), {"processes": [], "errors": []})

    def test_bad_file_does_not_hide_healthy_file(self):
        self.write((json.dumps(window()) + "\n").encode())
        (self.root / "topic_freq.999999.log").write_text("foreign file\n")
        result = read_directory(self.root)
        self.assertEqual(len(result["processes"]), 1)
        self.assertEqual(len(result["errors"]), 1)

    def test_file_count_is_bounded(self):
        for pid in (1, 2):
            (self.root / f"topic_freq.{pid}.log").write_text("\n")
        with self.assertRaisesRegex(ValueError, "More than"):
            read_directory(self.root, max_files=1)


if __name__ == "__main__":
    unittest.main()
