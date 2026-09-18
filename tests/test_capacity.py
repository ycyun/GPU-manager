import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.capacity import CapacityManager


class CapacityTests(unittest.TestCase):
    def test_sysfs_profile_capacity_aggregates_per_vf_max_instances(self):
        with tempfile.TemporaryDirectory() as tmp:
            for vf_index, available in (("0", "5"), ("1", "5")):
                profile_dir = os.path.join(
                    tmp, f"0000:3b:00.{vf_index}", "mdev_supported_types", "nvidia-test"
                )
                os.makedirs(profile_dir)
                with open(os.path.join(profile_dir, "name"), "w") as f:
                    f.write("GRID TEST-1C")
                with open(os.path.join(profile_dir, "description"), "w") as f:
                    f.write("framebuffer=1024M, max_instance=4")
                with open(os.path.join(profile_dir, "available_instances"), "w") as f:
                    f.write(available)

            profiles = CapacityManager.get_supported_profiles_from_sysfs(
                "0000:3b:00.0", base_dir=tmp
            )

        self.assertEqual(profiles[0]["max_instances"], 4)
        self.assertEqual(profiles[0]["max_instances_total"], 8)
        self.assertEqual(profiles[0]["vf_count"], 2)
        self.assertEqual(profiles[0]["available_instances"], 10)

    @patch.object(CapacityManager, "get_supported_profiles_from_sysfs")
    def test_capacity_uses_aggregate_vf_max_instances(self, get_profiles):
        get_profiles.return_value = [{
            "profile_name": "GRID TEST-1C",
            "type_id": "nvidia-test",
            "memory_mb": 1024,
            "max_instances": 4,
            "max_instances_total": 8,
            "available_instances": 10,
        }]

        result = CapacityManager.calculate_remaining({
            "bus_id": "0000:3b:00.0",
            "mig_mode": "Disabled",
            "total_memory_mb": 16384,
            "free_memory_mb": 16384,
        }, [{"uuid": "u1", "type_id": "nvidia-test", "profile_name": "GRID TEST-1C"}])

        self.assertEqual(result[0]["created_count"], 1)
        self.assertEqual(result[0]["max_instances"], 8)
        self.assertEqual(result[0]["remaining_capacity"], 7)

    def test_mig_capacity_does_not_double_count_mapped_mdev(self):
        profiles = [{
            "profile_name": "GRID A100-1-10C",
            "type_id": "nvidia-1053",
            "memory_mb": 10240,
            "max_instances": 7,
            "available_instances": 7,
        }]
        gpu = {
            "bus_id": "0000:d8:00.0",
            "mig_mode": "Enabled",
            "total_memory_mb": 40960,
            "free_memory_mb": 40960,
        }
        active = [{
            "uuid": "mdev-1",
            "type_id": "nvidia-476",
            "profile_name": "GRID A100-3-20C",
            "gpu_instance_id": 3,
        }]

        result = CapacityManager.calculate_remaining(
            gpu,
            active,
            profiles=profiles,
            mig_instances=[{"gpu_instance_id": 3, "mig_profile": "3g.20gb"}],
            mdev_mapping_known=True,
        )

        self.assertEqual(result[0]["remaining_capacity"], 2)
        self.assertEqual(gpu["free_slices"], 4)

    def test_mig_capacity_adds_confirmed_unmapped_mdev_resources(self):
        profiles = [{
            "profile_name": "GRID A100-1-10C",
            "type_id": "nvidia-1053",
            "memory_mb": 10240,
            "max_instances": 7,
            "available_instances": 7,
        }]
        gpu = {
            "bus_id": "0000:d8:00.0",
            "mig_mode": "Enabled",
            "total_memory_mb": 40960,
            "free_memory_mb": 40960,
        }
        active = [{
            "uuid": "mdev-1",
            "type_id": "nvidia-1053",
            "profile_name": "GRID A100-1-10C",
            "gpu_instance_id": None,
        }]

        result = CapacityManager.calculate_remaining(
            gpu,
            active,
            profiles=profiles,
            mig_instances=[{"gpu_instance_id": 3, "mig_profile": "3g.20gb"}],
            mdev_mapping_known=True,
        )

        self.assertEqual(result[0]["remaining_capacity"], 1)
        self.assertEqual(gpu["free_slices"], 3)

    def test_mig_capacity_reuses_positive_sysfs_slot_with_orphan_gi(self):
        profiles = [{
            "profile_name": "GRID A100-2-10C",
            "type_id": "nvidia-475",
            "memory_mb": 10240,
            "max_instances": 7,
            "available_instances": 1,
        }]
        gpu = {
            "bus_id": "0000:d8:00.0",
            "mig_mode": "Enabled",
            "total_memory_mb": 40960,
            "free_memory_mb": 40960,
        }
        active = [
            {"uuid": "mdev-2", "type_id": "nvidia-475", "profile_name": "GRID A100-2-10C", "gpu_instance_id": None},
            {"uuid": "mdev-3", "type_id": "nvidia-475", "profile_name": "GRID A100-2-10C", "gpu_instance_id": None},
        ]

        result = CapacityManager.calculate_remaining(
            gpu,
            active,
            profiles=profiles,
            mig_instances=[
                {"gpu_instance_id": 3, "mig_profile": "2g.10gb"},
                {"gpu_instance_id": 4, "mig_profile": "2g.10gb"},
                {"gpu_instance_id": 5, "mig_profile": "2g.10gb"},
            ],
            mdev_mapping_known=True,
        )

        self.assertEqual(result[0]["remaining_capacity"], 1)

    @patch.object(CapacityManager, "get_supported_profiles_from_sysfs")
    @patch("modules.capacity.GPUInfoManager.get_mig_instances")
    def test_mig_capacity_accounts_for_hardware_slices(self, get_mig_instances, get_profiles):
        get_profiles.return_value = [{
            "profile_name": "grid_a100-3g.20gb",
            "type_id": "nvidia-476",
            "memory_mb": 20480,
            "max_instances": 2,
        }]
        get_mig_instances.return_value = [{"gpu_instance_id": 4, "mig_profile": "3g.20gb"}]
        gpu = {
            "bus_id": "0000:3b:00.0",
            "mig_mode": "Enabled",
            "total_memory_mb": 40960,
            "free_memory_mb": 40960,
        }

        result = CapacityManager.calculate_remaining(gpu, [])

        self.assertEqual(result[0]["created_count"], 0)
        self.assertEqual(result[0]["remaining_capacity"], 1)
        self.assertEqual(gpu["free_slices"], 4)

    @patch.object(CapacityManager, "get_supported_profiles_from_sysfs")
    def test_capacity_deducts_active_mdev_memory(self, get_profiles):
        get_profiles.return_value = [{
            "profile_name": "grid_a100-10c",
            "type_id": "nvidia-471",
            "memory_mb": 10240,
            "max_instances": 4,
        }]
        gpu = {
            "bus_id": "0000:3b:00.0",
            "mig_mode": "Disabled",
            "total_memory_mb": 40960,
            "free_memory_mb": 40960,
        }
        active = [{"uuid": "u1", "type_id": "nvidia-471", "profile_name": "grid_a100-10c"}]

        result = CapacityManager.calculate_remaining(gpu, active)

        self.assertEqual(result[0]["created_count"], 1)
        self.assertEqual(result[0]["remaining_capacity"], 3)

    @patch.object(CapacityManager, "get_supported_profiles_from_sysfs", return_value=[])
    def test_capacity_does_not_use_static_profile_fallback(self, _profiles):
        result = CapacityManager.calculate_remaining({
            "bus_id": "0000:3b:00.0",
            "mig_mode": "Disabled",
            "total_memory_mb": 40960,
            "free_memory_mb": 40960,
        }, [])

        self.assertEqual(result, [])

    @patch.object(CapacityManager, "get_supported_profiles_from_sysfs", return_value=[{
        "profile_name": "grid_a100-10c",
        "type_id": "nvidia-471",
        "memory_mb": 10240,
        "max_instances": 4,
        "available_instances": 1,
    }])
    def test_capacity_respects_runtime_available_instances(self, _profiles):
        result = CapacityManager.calculate_remaining({
            "bus_id": "0000:3b:00.0",
            "mig_mode": "Disabled",
            "total_memory_mb": 40960,
            "free_memory_mb": 40960,
        }, [])

        self.assertEqual(result[0]["remaining_capacity"], 1)

    @patch.object(CapacityManager, "get_supported_profiles_from_sysfs")
    @patch("modules.capacity.GPUInfoManager.get_mig_instances")
    def test_capacity_reuses_supplied_runtime_snapshots(self, get_migs, get_profiles):
        supplied_profiles = [{
            "profile_name": "grid_a100-10c",
            "type_id": "nvidia-471",
            "memory_mb": 10240,
            "max_instances": 4,
        }]
        result = CapacityManager.calculate_remaining({
            "bus_id": "0000:3b:00.0",
            "mig_mode": "Disabled",
            "total_memory_mb": 40960,
            "free_memory_mb": 40960,
        }, [], profiles=supplied_profiles, mig_instances=[])

        self.assertEqual(result[0]["remaining_capacity"], 4)
        get_profiles.assert_not_called()
        get_migs.assert_not_called()


if __name__ == "__main__":
    unittest.main()
