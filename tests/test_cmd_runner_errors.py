import os
import sys
import subprocess
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.cmd_runner import run_cmd


class CommandRunnerErrorTests(unittest.TestCase):
    @patch("modules.cmd_runner.subprocess.run", side_effect=FileNotFoundError(2, "not found", "nvidia-smi"))
    def test_command_not_found_has_distinct_exit_code(self, _run):
        result = run_cmd(["nvidia-smi"])

        self.assertEqual(result.returncode, 127)
        self.assertIn("command not found", result.stderr)

    @patch("modules.cmd_runner.subprocess.run", side_effect=PermissionError(13, "denied", "mdevctl"))
    def test_permission_denied_has_distinct_exit_code(self, _run):
        result = run_cmd(["mdevctl", "list"])

        self.assertEqual(result.returncode, 126)
        self.assertIn("permission denied", result.stderr)


if __name__ == "__main__":
    unittest.main()
