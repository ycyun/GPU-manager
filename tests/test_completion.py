import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from cli import get_completion_values


class CompletionTests(unittest.TestCase):
    GPU = {"index": 0, "bus_id": "0000:3b:00.0", "mig_mode": "Disabled"}

    @patch("cli.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("cli.CapacityManager.get_supported_profiles_from_sysfs", return_value=[])
    @patch("cli.GPUInfoManager.find_gpu")
    @patch("cli.GPUInfoManager.get_all_gpus", return_value=[])
    def test_profile_completion_does_not_use_static_fallback(
        self, _gpus, find_gpu, _profiles, _active
    ):
        find_gpu.return_value = self.GPU

        self.assertEqual(get_completion_values("profile", "0"), [])

    @patch("cli.GPUInfoManager.get_active_mdevs_status", return_value=([], False))
    @patch("cli.CapacityManager.get_supported_profiles_from_sysfs", return_value=[
        {"profile_name": "GRID A100-10C", "type_id": "nvidia-471"}
    ])
    @patch("cli.GPUInfoManager.find_gpu")
    @patch("cli.GPUInfoManager.get_all_gpus", return_value=[])
    def test_count_completion_requires_complete_mdev_snapshot(
        self, _gpus, find_gpu, _profiles, _active
    ):
        find_gpu.return_value = self.GPU

        self.assertEqual(get_completion_values("count", "0", "GRID A100-10C"), [])

    @patch("cli.CapacityManager.calculate_remaining", return_value=[
        {"profile_name": "GRID A100-10C", "remaining_capacity": 2}
    ])
    @patch("cli.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("cli.CapacityManager.get_supported_profiles_from_sysfs", return_value=[
        {"profile_name": "GRID A100-10C", "type_id": "nvidia-471"}
    ])
    @patch("cli.GPUInfoManager.find_gpu")
    @patch("cli.GPUInfoManager.get_all_gpus", return_value=[])
    def test_count_completion_uses_runtime_remaining_capacity(
        self, _gpus, find_gpu, _profiles, _active, _remaining
    ):
        find_gpu.return_value = self.GPU

        self.assertEqual(
            get_completion_values("count", "0", "GRID A100-10C"), ["1", "2"]
        )

    @patch("cli.GPUInfoManager.get_mig_instances", return_value=[])
    @patch("cli.CapacityManager.calculate_remaining", return_value=[
        {"profile_name": "GRID A100-10C", "remaining_capacity": 1}
    ])
    @patch("cli.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("cli.CapacityManager.get_supported_profiles_from_sysfs", return_value=[
        {"profile_name": "GRID A100-10C", "type_id": "nvidia-471"}
    ])
    @patch("cli.GPUInfoManager.find_gpu")
    @patch("cli.GPUInfoManager.get_all_gpus", return_value=[])
    def test_runtime_completion_passes_one_snapshot_to_capacity(
        self, _gpus, find_gpu, _profiles, _active, calculate, _migs
    ):
        find_gpu.return_value = self.GPU

        get_completion_values("profile", "0")

        calculate.assert_called_once()
        self.assertEqual(calculate.call_args.kwargs["profiles"][0]["type_id"], "nvidia-471")


if __name__ == "__main__":
    unittest.main()
