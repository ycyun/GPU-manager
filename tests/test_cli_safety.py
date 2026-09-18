import os
import sys
import unittest
from argparse import Namespace
from io import StringIO
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from cli import handle_reset, handle_set, main


class CLISafetyTests(unittest.TestCase):
    @patch("cli.check_preflight_warnings")
    def test_set_rejects_positional_mode_and_flag(self, _warnings):
        args = Namespace(
            output="json", gpu="0", mode="mig", mig=True, vgpu=False,
            passthrough=False, no_reset=True,
        )
        with patch("sys.stdout", StringIO()):
            result = handle_set(args)

        self.assertEqual(result["status"], "error")

    def test_delete_uuid_and_all_are_parser_exclusive(self):
        with patch("sys.stderr", StringIO()):
            with self.assertRaises(SystemExit) as context:
                main(["delete", "--uuid", "u1", "--all"])

        self.assertEqual(context.exception.code, 2)

    def test_reset_gpu_and_all_are_rejected(self):
        args = Namespace(output="json", gpu="0", all=True)
        with patch("sys.stdout", StringIO()):
            result = handle_reset(args)

        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
