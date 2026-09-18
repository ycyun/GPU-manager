import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.resource_lock import lock_gpu_operation


class ResourceLockDecoratorTests(unittest.TestCase):
    def test_all_identifier_locks_each_gpu_before_operation(self):
        calls = []

        @lock_gpu_operation
        def operation(gpu_identifier):
            calls.append(gpu_identifier)
            return {"status": "success"}

        with tempfile.TemporaryDirectory() as lock_dir, patch.dict(
            os.environ, {"GPU_MANAGER_LOCK_DIR": lock_dir}
        ), patch("modules.gpu_info.GPUInfoManager.get_all_gpus", return_value=[
            {"bus_id": "0000:d8:00.0", "index": 1},
            {"bus_id": "0000:3b:00.0", "index": 0},
        ]), patch("modules.gpu_info.GPUInfoManager.find_gpu", return_value=None):
            result = operation("all")
            self.assertEqual(len(os.listdir(lock_dir)), 2)

        self.assertEqual(result["status"], "success")
        self.assertEqual(calls, ["all"])


if __name__ == "__main__":
    unittest.main()
