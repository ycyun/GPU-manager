import os
import sys
import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.package_manager import PackageManager


class PackageManagerTests(unittest.TestCase):
    @patch("modules.package_manager.shutil.which")
    def test_ablestack_backends_are_mapped_separately(self, which):
        which.side_effect = lambda name: f"/usr/bin/{name}" if name in {"aspm", "aspkg"} else None

        manager = PackageManager.detect()

        self.assertEqual(manager.install_name, "aspm")
        self.assertEqual(manager.query_name, "aspkg")
        self.assertTrue(manager.can_install)

    @patch("modules.package_manager.shutil.which")
    def test_rpm_only_environment_is_query_only(self, which):
        which.side_effect = lambda name: "/usr/bin/rpm" if name == "rpm" else None

        manager = PackageManager.detect()

        self.assertEqual(manager.query_name, "rpm")
        self.assertIsNone(manager.install_name)
        self.assertFalse(manager.can_install)

    @patch("modules.package_manager.shutil.which")
    def test_debian_backends_are_detected(self, which):
        which.side_effect = lambda name: f"/usr/bin/{name}" if name in {"apt-get", "dpkg"} else None

        manager = PackageManager.detect()

        self.assertEqual(manager.install_name, "apt-get")
        self.assertEqual(manager.query_name, "dpkg")
        self.assertTrue(manager.can_install)

    @patch("modules.package_manager.run_cmd")
    @patch("modules.package_manager.shutil.which", return_value="/usr/bin/aspm")
    def test_install_returns_command_result(self, _which, run_cmd):
        run_cmd.return_value = CompletedProcess(
            args=["aspm", "install", "-y", "mdevctl"],
            returncode=0,
            stdout="installed",
            stderr="",
        )
        manager = PackageManager(install_name="aspm", query_name="aspkg")

        result = manager.install("mdevctl")

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["command"], ["/usr/bin/aspm", "install", "-y", "mdevctl"])


if __name__ == "__main__":
    unittest.main()
