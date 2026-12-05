import struct
import unittest

from pulse_docker.docker import demultiplex, DockerError


class DockerFramingTests(unittest.TestCase):
    def test_interleaved_stdout_and_stderr(self):
        def frame(stream, content):
            return struct.pack(">BxxxI", stream, len(content)) + content
        data = frame(1, b'{"a":') + frame(2, b"warning") + frame(1, b"1}")
        self.assertEqual(demultiplex(data), (b'{"a":1}', b"warning"))

    def test_truncated_frame_is_rejected(self):
        for data in (b"\1", struct.pack(">BxxxI", 1, 30) + b"short",
                     struct.pack(">BxxxI", 4, 0)):
            with self.assertRaises(DockerError):
                demultiplex(data)


if __name__ == "__main__":
    unittest.main()
