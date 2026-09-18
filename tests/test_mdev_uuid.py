import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.mdev_manager import MDEVManager


class MDEVUUIDTests(unittest.TestCase):
    @patch("modules.mdev_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Disabled"
    })
    @patch("modules.mdev_manager.run_cmd")
    def test_invalid_custom_uuid_is_rejected_before_commands(self, run_cmd, _find_gpu):
        result = MDEVManager.create_mdev(
            "0", "grid_a100-10c", custom_uuid="not-a-uuid"
        )

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "invalid_uuid")
        run_cmd.assert_not_called()


if __name__ == "__main__":
    unittest.main()
