import os
import sys
import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.mdev_manager import MDEVManager


class MDEVManagerTests(unittest.TestCase):
    @patch("modules.mdev_manager.CapacityManager.calculate_remaining", return_value=[
        {"type_id": "nvidia-471", "remaining_capacity": 2}
    ])
    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs", return_value=[])
    @patch("modules.mdev_manager.CapacityManager.get_supported_profiles_from_sysfs", return_value=[
        {"profile_name": "grid_a100-10c", "type_id": "nvidia-471"}
    ])
    @patch("modules.mdev_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    def test_remaining_capacity_resolves_profile_by_name(
        self, _find_gpu, _profiles, _active_mdevs, _remaining
    ):
        result = MDEVManager.get_remaining_capacity("0", "GRID A100-10C")

        self.assertEqual(result, 2)

    @patch("modules.mdev_manager.run_cmd")
    @patch("modules.mdev_manager.os.path.exists", return_value=True)
    def test_start_failure_undefines_persistent_definition(self, _exists, run_cmd):
        run_cmd.side_effect = [
            CompletedProcess(args=["mdevctl", "define"], returncode=0, stdout="", stderr=""),
            CompletedProcess(args=["mdevctl", "start"], returncode=1, stdout="", stderr="start failed"),
            CompletedProcess(args=["mdevctl", "undefine"], returncode=0, stdout="", stderr=""),
        ]

        with patch("modules.mdev_manager.GPUInfoManager.find_gpu", return_value={
            "bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Disabled"
        }), patch("modules.mdev_manager.CapacityManager.get_supported_profiles_from_sysfs", return_value=[{
            "profile_name": "grid_a100-10c", "type_id": "nvidia-471"
        }]), patch("modules.mdev_manager.GPUInfoManager.find_sysfs_mdev_dir", return_value="/sys/class/mdev_bus/0000:3b:00.4"):
            result = MDEVManager.create_mdev("0", "grid_a100-10c")

        self.assertEqual(result["status"], "error")
        self.assertIn("start failed", result["message"])
        self.assertEqual(run_cmd.call_args_list[2].args[0][:3], ["mdevctl", "undefine", "-u"])

    @patch("modules.mdev_manager.GPUInfoManager.find_sysfs_mdev_dir", return_value=None)
    @patch("modules.mdev_manager.GPUInfoManager.get_mig_instances_status", side_effect=[
        ([], True), ([{"gpu_instance_id": 7}], True)
    ])
    @patch("modules.mdev_manager.CapacityManager.get_supported_profiles_from_sysfs", return_value=[
        {"profile_name": "GRID A100-3-20C", "type_id": "nvidia-476"}
    ])
    @patch("modules.mdev_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Enabled"
    })
    @patch("modules.mdev_manager.run_cmd", side_effect=[
        CompletedProcess(args=["nvidia-smi", "mig", "-cgi"], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=["nvidia-smi", "mig", "-dci"], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=["nvidia-smi", "mig", "-dgi"], returncode=0, stdout="", stderr=""),
    ])
    def test_create_rolls_back_new_gi_when_no_vf_is_available(
        self, run_cmd, _find_gpu, _profiles, _migs, _find_vf
    ):
        result = MDEVManager.create_mdev("0", "GRID A100-3-20C")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["rollback"]["gpu_instances"][0]["gi_id"], 7)
        self.assertEqual(result["rollback"]["gpu_instances"][0]["status"], "success")
        self.assertEqual(run_cmd.call_args_list[-1].args[0], [
            "nvidia-smi", "mig", "-dgi", "-gi", "7", "-i", "0"
        ])

    @patch("modules.mdev_manager.GPUInfoManager.get_mig_instances_status", side_effect=[
        ([], True), ([{"gpu_instance_id": 7}], True)
    ])
    @patch("modules.mdev_manager.CapacityManager.get_supported_profiles_from_sysfs", return_value=[
        {"profile_name": "GRID A100-3-20C", "type_id": "nvidia-476"}
    ])
    @patch("modules.mdev_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Enabled"
    })
    @patch("modules.mdev_manager.GPUInfoManager.find_sysfs_mdev_dir", return_value=None)
    @patch("modules.mdev_manager.run_cmd", side_effect=[
        CompletedProcess(args=["nvidia-smi", "mig", "-cgi"], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=["nvidia-smi", "mig", "-dci"], returncode=1, stdout="", stderr="busy"),
        CompletedProcess(args=["nvidia-smi", "mig", "-dgi"], returncode=1, stdout="", stderr="busy"),
    ])
    def test_create_reports_failed_gi_rollback(self, run_cmd, _find_vf, _find_gpu, _profiles, _migs):
        result = MDEVManager.create_mdev("0", "GRID A100-3-20C")

        self.assertEqual(result["status"], "error")
        self.assertTrue(result["rollback"]["failed"])
        self.assertEqual(result["rollback"]["gpu_instances"][0]["compute_instance_return_code"], 1)
        self.assertEqual(result["rollback"]["gpu_instances"][0]["failed_stage"], "destroy_compute_instance")
        self.assertEqual(run_cmd.call_count, 2)

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=(
        [{"type_id": "nvidia-475"}, {"type_id": "nvidia-475"}], True
    ))
    def test_existing_gi_can_be_reused_for_free_mdev(self, _active_mdevs):
        self.assertTrue(MDEVManager.can_reuse_mig_instance(
            "0000:d8:00.0",
            {"type_id": "nvidia-475", "available_instances": 1},
            "2g.10gb",
            [
                {"gpu_instance_id": 3, "mig_profile": "2g.10gb"},
                {"gpu_instance_id": 4, "mig_profile": "2g.10gb"},
                {"gpu_instance_id": 5, "mig_profile": "2g.10gb"},
            ],
        ))

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=(
        [{"type_id": "nvidia-475"}, {"type_id": "nvidia-475"}], True
    ))
    def test_reusable_gi_ids_are_reported(self, _active_mdevs):
        result = MDEVManager.get_reusable_mig_instance_ids(
            "0000:d8:00.0",
            {"type_id": "nvidia-475", "available_instances": 1},
            "2g.10gb",
            [
                {"gpu_instance_id": 3, "mig_profile": "2g.10gb"},
                {"gpu_instance_id": 4, "mig_profile": "2g.10gb"},
                {"gpu_instance_id": 5, "mig_profile": "2g.10gb"},
            ],
        )

        self.assertEqual(result, [5])

    @patch("modules.mdev_manager.run_cmd", return_value=CompletedProcess(
        args=["nvidia-smi"], returncode=1, stdout="", stderr="busy"
    ))
    def test_gi_rollback_does_not_destroy_gi_when_ci_cleanup_fails(self, run_cmd):
        result = MDEVManager._rollback_created_gis("0", [7])

        self.assertTrue(result["failed"])
        self.assertEqual(result["gpu_instances"][0]["failed_stage"], "destroy_compute_instance")
        self.assertEqual(run_cmd.call_count, 1)
        self.assertNotIn("-dgi", run_cmd.call_args_list[0].args[0])

    @patch("modules.mdev_manager.GPUInfoManager.get_mig_instances_status", return_value=([], False))
    @patch("modules.mdev_manager.CapacityManager.get_supported_profiles_from_sysfs", return_value=[
        {"profile_name": "GRID A100-3-20C", "type_id": "nvidia-476"}
    ])
    @patch("modules.mdev_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Enabled"
    })
    @patch("modules.mdev_manager.run_cmd")
    def test_create_blocks_when_mig_state_is_unknown(
        self, run_cmd, _find_gpu, _profiles, _migs
    ):
        result = MDEVManager.create_mdev("0", "GRID A100-3-20C")

        self.assertEqual(result["code"], "mig_state_unknown")
        run_cmd.assert_not_called()

    @patch("modules.mdev_manager.time.sleep")
    @patch("modules.mdev_manager.GPUInfoManager.get_mig_instances", return_value=[
        {"gpu_instance_id": 1}, {"gpu_instance_id": 2}
    ])
    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([{"uuid": "mdev-1"}], True))
    @patch("modules.mdev_manager.run_cmd")
    def test_orphan_cleanup_skips_when_ownership_is_unknown(
        self, run_cmd, _active_mdevs, _mig_instances, _sleep
    ):
        result = MDEVManager.cleanup_orphan_gi("0000:3b:00.0", "0")

        self.assertEqual(result["status"], "skipped")
        run_cmd.assert_not_called()

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("modules.mdev_manager.run_cmd", return_value=CompletedProcess(
        args=["nvidia-smi"], returncode=1, stdout="", stderr="query failed"
    ))
    def test_orphan_cleanup_skips_when_mig_inspection_fails(self, run_cmd, _active_mdevs):
        result = MDEVManager.cleanup_orphan_gi("0000:3b:00.0", "0")

        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["return_code"], 1)
        self.assertEqual(run_cmd.call_count, 1)

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([], False))
    @patch("modules.mdev_manager.run_cmd")
    def test_orphan_cleanup_skips_when_mdev_snapshot_is_unknown(self, run_cmd, _active_mdevs):
        result = MDEVManager.cleanup_orphan_gi("0000:3b:00.0", "0")

        self.assertEqual(result["status"], "skipped")
        self.assertIn("incomplete", result["reason"])
        run_cmd.assert_not_called()

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("modules.mdev_manager.run_cmd", side_effect=[
        CompletedProcess(args=["nvidia-smi", "mig", "-lgi"], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=["nvidia-smi", "mig", "-dci"], returncode=1, stdout="", stderr="busy"),
    ])
    def test_orphan_cleanup_does_not_destroy_gi_when_ci_cleanup_fails(self, run_cmd, _active_mdevs):
        result = MDEVManager.cleanup_orphan_gi("0000:3b:00.0", "0")

        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(result["failed_stage"], "destroy_compute_instance")
        self.assertEqual(run_cmd.call_count, 2)

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([
        {"uuid": "mdev-in-use", "used_by_vm": "vm-1", "vm_mapping_known": True}
    ], True))
    @patch("modules.mdev_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    @patch("modules.mdev_manager.os.listdir", return_value=["0000:3b:00.0"])
    @patch("modules.mdev_manager.os.path.exists", return_value=True)
    @patch("modules.mdev_manager.run_cmd")
    def test_delete_rejects_mdev_attached_to_vm(
        self, run_cmd, _exists, _listdir, _find_gpu, _active_mdevs
    ):
        result = MDEVManager.delete_mdev("mdev-in-use")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_in_use")
        run_cmd.assert_not_called()

    @patch("modules.mdev_manager.gpu_lock")
    @patch("modules.mdev_manager.MDEVManager._delete_mdev_unlocked", return_value={"status": "success"})
    @patch("modules.mdev_manager.MDEVManager._find_mdev_parent", return_value="0000:3b:00.4")
    def test_delete_uses_parent_gpu_lock(self, _parent, delete_unlocked, gpu_lock):
        with gpu_lock.return_value:
            pass

        result = MDEVManager.delete_mdev("mdev-1")

        self.assertEqual(result["status"], "success")
        gpu_lock.assert_called_once_with("0000:3b:00.4")
        delete_unlocked.assert_called_once_with("mdev-1", "0000:3b:00.4")

    @patch("modules.mdev_manager.os.path.exists", return_value=False)
    @patch("modules.mdev_manager.GPUInfoManager.get_defined_mdevs_status", return_value=({}, True))
    @patch("modules.mdev_manager.run_cmd")
    def test_delete_reports_stop_failure(self, run_cmd, _defined, _exists):
        run_cmd.return_value = CompletedProcess(
            args=["mdevctl", "stop"], returncode=1, stdout="", stderr="busy"
        )

        result = MDEVManager._delete_mdev_unlocked("mdev-1")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_stop_failed")
        self.assertEqual(run_cmd.call_count, 1)

    @patch("modules.mdev_manager.os.path.exists", return_value=False)
    @patch("modules.mdev_manager.GPUInfoManager.get_defined_mdevs_status", return_value=({}, True))
    @patch("modules.mdev_manager.run_cmd")
    def test_delete_reports_undefine_failure(self, run_cmd, _defined, _exists):
        run_cmd.side_effect = [
            CompletedProcess(args=["mdevctl", "stop"], returncode=0, stdout="", stderr=""),
            CompletedProcess(args=["mdevctl", "undefine"], returncode=1, stdout="", stderr="defined"),
        ]

        result = MDEVManager._delete_mdev_unlocked("mdev-1")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_undefine_failed")
        self.assertEqual(run_cmd.call_count, 2)

    @patch("modules.mdev_manager.GPUInfoManager.get_mdev_vm_mapping_status", return_value=(
        {"mdev-1": "vm-1"}, True
    ))
    @patch("modules.mdev_manager.MDEVManager._find_mdev_parent", return_value=None)
    @patch("modules.mdev_manager.run_cmd")
    def test_delete_rejects_vm_mapping_without_sysfs_parent(
        self, run_cmd, _parent, _mapping
    ):
        result = MDEVManager.delete_mdev("mdev-1")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_in_use")
        run_cmd.assert_not_called()

    @patch("modules.mdev_manager.gpu_lock")
    @patch("modules.mdev_manager.MDEVManager._delete_mdev_unlocked", return_value={"status": "success"})
    @patch("modules.mdev_manager.GPUInfoManager.get_defined_mdevs_status", return_value=({
        "mdev-1": {"parent_pci": "0000:3b:00.4"}
    }, True))
    @patch("modules.mdev_manager.GPUInfoManager.get_mdev_vm_mapping_status", return_value=({}, True))
    @patch("modules.mdev_manager.MDEVManager._find_mdev_parent", return_value=None)
    def test_defined_only_mdev_uses_defined_parent_gpu_lock(
        self, _parent, _mapping, _defined, delete_unlocked, gpu_lock
    ):
        result = MDEVManager.delete_mdev("mdev-1")

        self.assertEqual(result["status"], "success")
        gpu_lock.assert_called_once_with("0000:3b:00.4")
        delete_unlocked.assert_called_once_with("mdev-1", "0000:3b:00.4")

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([
        {"uuid": "mdev-in-use", "used_by_vm": "vm-1", "vm_mapping_known": True},
        {"uuid": "mdev-free", "used_by_vm": None, "vm_mapping_known": True},
    ], True))
    @patch("modules.mdev_manager.GPUInfoManager.get_all_gpus", return_value=[
        {"bus_id": "0000:3b:00.0", "index": 0}
    ])
    def test_delete_all_rejects_before_deleting_any_mdev(self, _gpus, _active_mdevs):
        result = MDEVManager.delete_all("0")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["protected_mdevs"], [{
            "uuid": "mdev-in-use", "used_by_vm": "vm-1", "vm_mapping_known": True
        }])

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([
        {"uuid": "mdev-unknown", "used_by_vm": None, "vm_mapping_known": False}
    ], True))
    @patch("modules.mdev_manager.GPUInfoManager.get_all_gpus", return_value=[
        {"bus_id": "0000:3b:00.0", "index": 0}
    ])
    def test_delete_all_rejects_unknown_vm_mapping(self, _gpus, _active_mdevs):
        result = MDEVManager.delete_all("0")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_in_use")

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([], False))
    @patch("modules.mdev_manager.GPUInfoManager.get_all_gpus", return_value=[
        {"bus_id": "0000:3b:00.0", "index": 0}
    ])
    def test_delete_all_rejects_incomplete_mdev_snapshot(self, _gpus, _active_status):
        result = MDEVManager.delete_all("0")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_state_unknown")

    @patch("modules.mdev_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Disabled"
    })
    @patch("modules.mdev_manager.GPUInfoManager.get_all_gpus", return_value=[
        {"bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Disabled"}
    ])
    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([
        {"uuid": "mdev-1", "used_by_vm": None, "vm_mapping_known": True}
    ], True))
    @patch("modules.mdev_manager.run_cmd")
    def test_delete_all_reports_command_failure(self, run_cmd, _active, _gpus, _find_gpu):
        run_cmd.side_effect = [
            CompletedProcess(args=["mdevctl", "list"], returncode=0, stdout="", stderr=""),
            CompletedProcess(args=["mdevctl", "stop"], returncode=1, stdout="", stderr="busy"),
            CompletedProcess(args=["mdevctl", "undefine"], returncode=0, stdout="", stderr=""),
        ]

        result = MDEVManager.delete_all("0")

        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(result["failures"][0]["uuid"], "mdev-1")
        self.assertEqual(result["cleaned_uuids"], [])
        self.assertEqual(run_cmd.call_count, 2)

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=(
        [{"uuid": "mdev-1", "used_by_vm": None, "vm_mapping_known": True}], True
    ))
    @patch("modules.mdev_manager.GPUInfoManager.get_all_gpus", return_value=[{
        "bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Enabled"
    }])
    @patch("modules.mdev_manager.run_cmd", side_effect=[
        CompletedProcess(args=["mdevctl", "list", "--defined"], returncode=0,
                         stdout="mdev-1 0000:3b:00.4 nvidia-475 auto (active)\n", stderr=""),
        CompletedProcess(args=["mdevctl", "stop"], returncode=1, stdout="", stderr="busy"),
    ])
    def test_delete_all_preserves_mdev_and_skips_mig_cleanup_when_stop_fails(
        self, run_cmd, _gpus, _active_status
    ):
        result = MDEVManager.delete_all("0")

        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(result["failures"][0]["failed_stage"], "stop")
        self.assertEqual(run_cmd.call_count, 2)
        self.assertFalse(any("mig" in call.args[0] for call in run_cmd.call_args_list))

    @patch("modules.mdev_manager.GPUInfoManager.get_mdev_vm_mapping_status", return_value=({}, True))
    @patch("modules.mdev_manager.GPUInfoManager.get_defined_mdevs_status", return_value=({}, True))
    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", side_effect=[([], True), ([], False)])
    @patch("modules.mdev_manager.GPUInfoManager.get_all_gpus", return_value=[
        {"bus_id": "0000:3b:00.0", "index": 0},
        {"bus_id": "0000:d8:00.0", "index": 1},
    ])
    @patch("modules.mdev_manager.run_cmd")
    def test_delete_all_preflights_all_gpus_before_destructive_commands(
        self, run_cmd, _gpus, _active_status, _defined, _mapping
    ):
        result = MDEVManager.delete_all()

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_state_unknown")
        self.assertEqual(result["gpu"], "0000:d8:00.0")
        run_cmd.assert_not_called()

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("modules.mdev_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    @patch("modules.mdev_manager.GPUInfoManager.get_all_gpus", return_value=[
        {"bus_id": "0000:3b:00.0", "index": 0}
    ])
    @patch("modules.mdev_manager.run_cmd", return_value=CompletedProcess(
        args=["mdevctl", "list", "--defined"], returncode=1, stdout="", stderr="failed"
    ))
    def test_delete_all_blocks_when_defined_state_query_fails(
        self, run_cmd, _gpus, _find_gpu, _active_status
    ):
        result = MDEVManager.delete_all("0")

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_state_unknown")
        self.assertEqual(result["failed_stage"], "list_defined")
        self.assertEqual(run_cmd.call_count, 1)

    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([
        {"uuid": "mdev-active", "used_by_vm": None, "vm_mapping_known": True}
    ], True))
    @patch("modules.mdev_manager.GPUInfoManager.get_all_gpus", return_value=[
        {"bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Disabled"}
    ])
    @patch("modules.mdev_manager.run_cmd", return_value=CompletedProcess(
        args=["mdevctl", "list", "--defined"], returncode=1, stdout="", stderr="failed"
    ))
    def test_delete_all_checks_defined_state_before_stop(
        self, run_cmd, _gpus, _active_status
    ):
        result = MDEVManager.delete_all("0")

        self.assertEqual(result["code"], "mdev_state_unknown")
        self.assertEqual(run_cmd.call_count, 1)

    @patch("modules.mdev_manager.time.sleep")
    @patch("modules.mdev_manager.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("modules.mdev_manager.GPUInfoManager.get_all_gpus", return_value=[
        {"bus_id": "0000:3b:00.0", "index": 0, "mig_mode": "Enabled"}
    ])
    @patch("modules.mdev_manager.run_cmd", side_effect=[
        CompletedProcess(args=["mdevctl", "list"], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=["nvidia-smi", "mig", "-dci"], returncode=1, stdout="", stderr="busy"),
    ])
    def test_delete_all_does_not_destroy_gi_when_ci_cleanup_fails(
        self, run_cmd, _gpus, _active_status, _sleep
    ):
        result = MDEVManager.delete_all("0")

        self.assertEqual(result["status"], "partial_failure")
        self.assertEqual(result["failures"][0]["stage"], "mig_compute_destroy")
        self.assertEqual(run_cmd.call_count, 2)


if __name__ == "__main__":
    unittest.main()
