import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.doctor import DoctorManager


class DoctorSafetyTests(unittest.TestCase):
    def test_managed_file_backup_preserves_existing_content(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "managed.conf")
            with open(path, "w") as file:
                file.write("old\n")

            result = DoctorManager._write_managed_file(path, "new\n", "write_test_config")

            self.assertEqual(result["status"], "success")
            self.assertEqual(result["backup_file"], f"{path}.gpu-manager.bak")
            with open(path) as file:
                self.assertEqual(file.read(), "new\n")
            with open(result["backup_file"]) as file:
                self.assertEqual(file.read(), "old\n")

    @patch("modules.doctor.os.path.exists", return_value=False)
    def test_sriov_check_requires_sriov_manager_binary(self, _exists):
        result = DoctorManager.check_sriov_service()

        self.assertEqual(result["status"], "FAIL")
        self.assertIn("sriov-manage", result["details"])

    def test_fix_requires_explicit_confirmation(self):
        result = DoctorManager.fix_all()

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "confirmation_required")

    @patch("modules.doctor.run_cmd")
    @patch("modules.doctor.open")
    def test_dry_run_does_not_execute_commands_or_write_files(self, open_file, run_cmd):
        result = DoctorManager.fix_all(dry_run=True)

        self.assertEqual(result["status"], "success")
        self.assertTrue(result["dry_run"])
        self.assertTrue(result["actions_taken"])
        run_cmd.assert_not_called()
        open_file.assert_not_called()

    @patch("modules.doctor.os.geteuid", return_value=1000)
    def test_fix_requires_root(self, _geteuid):
        result = DoctorManager.fix_all(yes=True)

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "root_required")

    @patch("modules.doctor.DoctorManager.check_all", return_value={"overall_health": "FAIL", "checks": []})
    @patch("modules.doctor.os.makedirs")
    @patch("modules.doctor.open")
    @patch("modules.doctor.shutil.which", return_value="/usr/bin/mdevctl")
    @patch("modules.doctor.run_cmd")
    @patch("modules.doctor.os.geteuid", return_value=0)
    def test_fix_propagates_command_failures(
        self, _geteuid, run_cmd, _which, _open, _makedirs, _check
    ):
        run_cmd.return_value = type("Result", (), {
            "returncode": 1, "stdout": "", "stderr": "failed"
        })()

        result = DoctorManager.fix_all(yes=True)

        self.assertEqual(result["status"], "partial_failure")
        self.assertTrue(any(
            isinstance(item, dict) and item.get("status") == "error"
            for item in result["actions_taken"]
        ))
