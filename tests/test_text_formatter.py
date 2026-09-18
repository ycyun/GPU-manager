import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from formatters.text_formatter import TextFormatter


def mdev(used_by_vm=None):
    return {
        "uuid": "mdev-1",
        "profile_name": "GRID A100-10C",
        "type_id": "nvidia-471",
        "sysfs_path": "/sys/bus/mdev/devices/mdev-1",
        "persistent": True,
        "used_by_vm": used_by_vm,
    }


class TextFormatterTests(unittest.TestCase):
    def _data(self, used_by_vm=None):
        return {
            "status": "success",
            "gpu_nodes": [{
                "index": 0,
                "bus_id": "0000:3b:00.0",
                "model": "NVIDIA A100",
                "mig_mode": "Disabled",
                "mdev_devices": [mdev(used_by_vm)],
                "mig_instances": [],
            }],
        }

    def test_unused_mdev_omits_used_by_vm_none_line(self):
        output = TextFormatter().format_status(self._data())

        self.assertNotIn("Used By VM : None", output)
        self.assertNotIn("Used By VM", output)

    def test_used_mdev_keeps_vm_line(self):
        output = TextFormatter().format_status(self._data("vm-1"))

        self.assertIn("Used By VM : vm-1", output)

    def test_unknown_mapping_is_explicit(self):
        data = self._data()
        data["gpu_nodes"][0]["mdev_devices"][0]["vm_mapping_known"] = False

        output = TextFormatter().format_status(data)

        self.assertIn("Used By VM : Unknown (mapping unavailable)", output)

    def test_usage_summary_and_readiness_are_displayed(self):
        data = self._data()
        data["gpu_nodes"][0].update({
            "mdev_usage_summary": {"free": 1, "in_use": 0, "unknown": 0},
            "safe_for_mdev_delete": True,
            "safe_for_mig_targeted_delete": True,
        })
        data["gpu_nodes"][0]["mdev_devices"][0]["usage_state"] = "free"

        output = TextFormatter().format_status(data)

        self.assertIn("MDEV Usage: Free 1 / In Use 0 / Unknown 0", output)
        self.assertIn("Safe for MDEV Delete: Yes", output)
        self.assertIn("Usage State : free", output)


if __name__ == "__main__":
    unittest.main()
