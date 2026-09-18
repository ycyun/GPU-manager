import os
import sys
import subprocess
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.cmd_runner import run_cmd


class CommandRunnerTests(unittest.TestCase):
    @patch("modules.cmd_runner.subprocess.run", side_effect=subprocess.TimeoutExpired(["virsh", "dumpxml"], 5))
    def test_timeout_is_returned_as_command_failure(self, run):
        result = run_cmd(["virsh", "dumpxml"], timeout=5)

        self.assertEqual(result.returncode, 124)
        self.assertIn("timed out after 5s", result.stderr)
        run.assert_called_once_with(["virsh", "dumpxml"], capture_output=True, text=True, timeout=5)

    @patch("modules.cmd_runner.subprocess.run", side_effect=subprocess.TimeoutExpired(["nvidia-smi"], 1))
    def test_timeout_with_check_raises(self, _run):
        with self.assertRaises(subprocess.CalledProcessError) as context:
            run_cmd(["nvidia-smi"], check=True, timeout=1)

        self.assertEqual(context.exception.returncode, 124)


if __name__ == "__main__":
    unittest.main()
