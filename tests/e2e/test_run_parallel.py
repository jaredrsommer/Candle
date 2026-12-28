"""The runner itself: what it says about a test that does not end."""

import subprocess
import unittest
from unittest import mock

import run_parallel


class Timeout(unittest.TestCase):
    def test_output_is_text(self):
        for output, text in ((b"line 1\nline 2 \xff\n", "line 1\nline 2 \ufffd\n"),
                             ("line 1\n", "line 1\n"), (None, "")):
            with self.subTest(output):
                late = subprocess.TimeoutExpired("test", 1, output=output)
                with mock.patch.object(subprocess, "run", side_effect=late):
                    name, result, _, shown = run_parallel.run("some.test")
                self.assertEqual((name, result), ("some.test", "FAILED"))
                self.assertEqual(shown, f"{text}\nstill running after {run_parallel.TIMEOUT} s")


if __name__ == "__main__":
    unittest.main()
