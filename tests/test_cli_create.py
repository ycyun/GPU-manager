import json
import os
import sys
import unittest
from argparse import Namespace
from unittest.mock import patch
from io import StringIO

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from cli import handle_create, main


class CreateCommandTests(unittest.TestCase):
    def _args(self, count=1, uuid=None):
        return Namespace(
            output="json",
            gpu="0",
            profile="grid_a100-10c",
            uuid=uuid,
            count=count,
            non_persistent=False,
        )

    @patch("cli.check_preflight_warnings")
    @patch("cli.MDEVManager.get_remaining_capacity", return_value=None)
    @patch("cli.MDEVManager.create_mdev")
    def test_create_count_creates_requested_number(self, create_mdev, _capacity, _warnings):
        create_mdev.side_effect = [
            {"status": "success", "mdev_uuid": "u1"},
            {"status": "success", "mdev_uuid": "u2"},
        ]
        output = StringIO()
        with patch("sys.stdout", output):
            handle_create(self._args(count=2))

        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["requested_count"], 2)
        self.assertEqual(len(result["created_items"]), 2)
        self.assertEqual(create_mdev.call_count, 2)

    @patch("cli.check_preflight_warnings")
    @patch("cli.MDEVManager.get_remaining_capacity", return_value=None)
    @patch("cli.MDEVManager.create_mdev")
    def test_create_count_reports_partial_failure(self, create_mdev, _capacity, _warnings):
        create_mdev.side_effect = [
            {"status": "success", "mdev_uuid": "u1"},
            {"status": "error", "message": "capacity exhausted"},
        ]
        output = StringIO()
        with patch("sys.stdout", output):
            handle_create(self._args(count=2))

        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(len(result["created_items"]), 1)
        self.assertEqual(result["error"]["message"], "capacity exhausted")

    @patch("cli.check_preflight_warnings")
    @patch("cli.MDEVManager.create_mdev")
    @patch("cli.MDEVManager.get_remaining_capacity", return_value=1)
    def test_create_count_rejects_capacity_overflow(self, _capacity, create_mdev, _warnings):
        output = StringIO()
        with patch("sys.stdout", output):
            result = handle_create(self._args(count=2))

        payload = json.loads(output.getvalue())
        self.assertEqual(result["code"], "capacity_exceeded")
        self.assertEqual(payload["remaining_capacity"], 1)
        create_mdev.assert_not_called()

    @patch("cli.check_preflight_warnings")
    @patch("cli.MDEVManager.create_mdev")
    @patch("cli.MDEVManager.get_remaining_capacity", return_value=0)
    def test_single_create_rejects_zero_capacity(self, _capacity, create_mdev, _warnings):
        output = StringIO()
        with patch("sys.stdout", output):
            result = handle_create(self._args(count=1))

        self.assertEqual(result["code"], "capacity_exceeded")
        self.assertEqual(json.loads(output.getvalue())["remaining_capacity"], 0)
        create_mdev.assert_not_called()

    @patch("cli.check_preflight_warnings")
    def test_uuid_and_multiple_count_are_rejected(self, _warnings):
        output = StringIO()
        with patch("sys.stdout", output):
            handle_create(self._args(count=2, uuid="u1"))

        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "error")

    @patch("cli.check_preflight_warnings")
    @patch("cli.MDEVManager.create_mdev", return_value={
        "status": "success", "mdev_uuid": "u1"
    })
    def test_main_returns_zero_for_successful_create(self, _create_mdev, _warnings):
        with patch("sys.stdout", StringIO()):
            code = main([
                "create", "--gpu", "0", "--profile", "grid_a100-10c",
                "--non-persistent", "--output", "json",
            ])

        self.assertEqual(code, 0)

    @patch("cli.check_preflight_warnings")
    @patch("cli.MDEVManager.create_mdev", return_value={
        "status": "error", "message": "capacity exhausted"
    })
    def test_main_returns_nonzero_for_failed_create(self, _create_mdev, _warnings):
        with patch("sys.stdout", StringIO()):
            code = main([
                "create", "--gpu", "0", "--profile", "grid_a100-10c",
                "--non-persistent", "--output", "json",
            ])

        self.assertEqual(code, 1)

    def test_persistence_options_are_mutually_exclusive(self):
        with patch("sys.stderr", StringIO()):
            with self.assertRaises(SystemExit) as context:
                main([
                    "create", "--gpu", "0", "--profile", "grid_a100-10c",
                    "--persistent", "--non-persistent",
                ])

        self.assertEqual(context.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
