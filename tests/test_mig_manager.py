import os
import sys
import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.mig_manager import MIGManager


class MIGManagerTests(unittest.TestCase):
    @patch.object(MIGManager, "set_mig_mode")
    @patch("modules.mig_manager.MDEVManager.delete_all")
    @patch("modules.mig_manager.GPUInfoManager.find_gpu")
    def test_invalid_mode_is_rejected_before_cleanup(self, find_gpu, delete_all, set_mig_mode):
        find_gpu.return_value = {"bus_id": "0000:3b:00.0", "index": 0}

        result = MIGManager.set_gpu_mode("0", "invalid")

        self.assertEqual(result["status"], "error")
        delete_all.assert_not_called()
        set_mig_mode.assert_not_called()

    @patch("modules.mig_manager.MDEVManager.delete_all", return_value={
        "status": "error", "code": "mdev_in_use"
    })
    @patch("modules.mig_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    def test_mode_change_stops_when_cleanup_is_blocked(self, _find_gpu, delete_all):
        result = MIGManager.set_gpu_mode("0", "mig")

        self.assertEqual(result["status"], "error")
        delete_all.assert_called_once_with(gpu_identifier="0000:3b:00.0")

    @patch("modules.mig_manager.GPUInfoManager.find_gpu")
    @patch("modules.mig_manager.run_cmd")
    def test_mig_mode_command_failure_is_error(self, run_cmd, find_gpu):
        find_gpu.return_value = {"bus_id": "0000:3b:00.0", "index": 0}
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi"], returncode=1, stdout="", stderr="permission denied"
        )

        result = MIGManager.set_mig_mode("0", enable=True, reset=False)

        self.assertEqual(result["status"], "error")
        self.assertIn("permission denied", result["message"])

    @patch("modules.mig_manager.GPUInfoManager.get_mig_instances_status", return_value=([{"gpu_instance_id": 4, "mig_profile": "3g.20gb"}], True))
    @patch("modules.mig_manager.GPUInfoManager.get_active_mdevs")
    @patch("modules.mig_manager.GPUInfoManager.find_gpu")
    @patch("modules.mig_manager.run_cmd")
    def test_targeted_destroy_does_not_delete_all_mdevs(
        self, run_cmd, find_gpu, get_active_mdevs, get_mig_instances
    ):
        find_gpu.return_value = {"bus_id": "0000:3b:00.0", "index": 0}
        get_active_mdevs.return_value = [{"uuid": "mdev-1"}]
        run_cmd.side_effect = [
            CompletedProcess(args=["nvidia-smi"], returncode=0, stdout="", stderr=""),
            CompletedProcess(args=["nvidia-smi"], returncode=0, stdout="", stderr=""),
        ]

        result = MIGManager.destroy_mig("0", gi_id=4)

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["target_gi_id"], 4)
        self.assertTrue(all(call.args[0][0] == "nvidia-smi" for call in run_cmd.call_args_list))
        get_active_mdevs.assert_not_called()

    @patch("modules.mig_manager.GPUInfoManager.get_mig_instances_status", return_value=([
        {"gpu_instance_id": 4, "mig_profile": "3g.20gb"}
    ], True))
    @patch("modules.mig_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    @patch("modules.mig_manager.run_cmd", return_value=CompletedProcess(
        args=["nvidia-smi"], returncode=1, stdout="", stderr="busy"
    ))
    def test_targeted_destroy_reports_compute_instance_failure(self, run_cmd, _find_gpu, _get_mig_instances):
        result = MIGManager.destroy_mig("0", gi_id=4)

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mig_compute_destroy_failed")
        self.assertEqual(run_cmd.call_count, 1)

    @patch("modules.mig_manager.GPUInfoManager.get_mig_instances_status", return_value=([
        {"gpu_instance_id": 4, "mig_profile": "2g.10gb"}
    ], True))
    @patch("modules.mig_manager.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("modules.mig_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    @patch("modules.mig_manager.run_cmd", side_effect=[
        CompletedProcess(args=["nvidia-smi", "mig", "-dci"], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=["nvidia-smi", "mig", "-dgi"], returncode=1, stdout="", stderr="busy"),
    ])
    def test_targeted_destroy_reports_gpu_instance_failure(
        self, run_cmd, _find_gpu, _active_status, _migs
    ):
        result = MIGManager.destroy_mig("0", gi_id=4)

        self.assertEqual(result["code"], "mig_gpu_destroy_failed")
        self.assertEqual(result["failed_stage"], "destroy_gpu_instance")
        self.assertEqual(run_cmd.call_count, 2)

    @patch("modules.mig_manager.GPUInfoManager.get_vgpu_mdev_mapping_status", return_value=(
        {"mdev-1": {"gpu_instance_id": 4}}, True
    ))
    @patch("modules.mig_manager.GPUInfoManager.get_active_mdevs_status", return_value=(
        [{"uuid": "mdev-1", "used_by_vm": "vm-1", "vm_mapping_known": True}], True
    ))
    @patch("modules.mig_manager.GPUInfoManager.get_mig_instances_status", return_value=([
        {"gpu_instance_id": 4, "mig_profile": "3g.20gb"}
    ], True))
    @patch("modules.mig_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    @patch("modules.mig_manager.run_cmd")
    def test_targeted_destroy_blocks_mapped_vm_mdev(
        self, run_cmd, _find_gpu, _get_mig_instances, _active_status, _mapping
    ):
        result = MIGManager.destroy_mig("0", gi_id=4)

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_in_use")
        self.assertEqual(result["protected_mdevs"], ["mdev-1"])
        run_cmd.assert_not_called()

    @patch("modules.mig_manager.MDEVManager.delete_mdev", return_value={"status": "success"})
    @patch("modules.mig_manager.GPUInfoManager.get_vgpu_mdev_mapping_status", return_value=(
        {"mdev-target": {"gpu_instance_id": 4}}, True
    ))
    @patch("modules.mig_manager.GPUInfoManager.get_active_mdevs_status", return_value=(
        [
            {"uuid": "mdev-target", "used_by_vm": None, "vm_mapping_known": True},
            {"uuid": "mdev-free-unresolved", "used_by_vm": None, "vm_mapping_known": True},
        ], True
    ))
    @patch("modules.mig_manager.GPUInfoManager.get_mig_instances_status", return_value=([
        {"gpu_instance_id": 4, "mig_profile": "3g.20gb"}
    ], True))
    @patch("modules.mig_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    @patch("modules.mig_manager.run_cmd", side_effect=[
        CompletedProcess(args=["nvidia-smi", "mig", "-dci"], returncode=0, stdout="", stderr=""),
        CompletedProcess(args=["nvidia-smi", "mig", "-dgi"], returncode=0, stdout="", stderr=""),
    ])
    def test_targeted_destroy_allows_free_unresolved_mdev(
        self, run_cmd, _find_gpu, _get_migs, _active_status, _mapping, delete_mdev
    ):
        result = MIGManager.destroy_mig("0", gi_id=4)

        self.assertEqual(result["status"], "success")
        delete_mdev.assert_called_once_with("mdev-target")

    @patch("modules.mig_manager.GPUInfoManager.get_mig_instances_status", return_value=([], True))
    @patch("modules.mig_manager.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("modules.mig_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    @patch("modules.mig_manager.run_cmd", return_value=CompletedProcess(
        args=["mdevctl", "list", "--defined"], returncode=1, stdout="", stderr="failed"
    ))
    def test_destroy_all_blocks_when_defined_state_query_fails(
        self, run_cmd, _find_gpu, _active_status, _migs
    ):
        result = MIGManager.destroy_mig("0", destroy_all=True)

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "mdev_state_unknown")
        run_cmd.assert_called_once_with(["mdevctl", "list", "--defined"])

    @patch("modules.mig_manager.GPUInfoManager.get_mig_instances_status", return_value=([], False))
    @patch("modules.mig_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    @patch("modules.mig_manager.run_cmd")
    def test_destroy_blocks_when_mig_state_is_unknown(self, run_cmd, _find_gpu, _migs):
        result = MIGManager.destroy_mig("0", destroy_all=True)

        self.assertEqual(result["code"], "mig_state_unknown")
        run_cmd.assert_not_called()

    @patch("modules.mig_manager.GPUInfoManager.get_mig_instances_status", return_value=([
        {"gpu_instance_id": 4, "mig_profile": "2g.10gb"}
    ], True))
    @patch("modules.mig_manager.GPUInfoManager.get_active_mdevs_status", return_value=([
        {"uuid": "mdev-1", "used_by_vm": None, "vm_mapping_known": True}
    ], True))
    @patch("modules.mig_manager.GPUInfoManager.find_gpu", return_value={
        "bus_id": "0000:3b:00.0", "index": 0
    })
    @patch("modules.mig_manager.run_cmd", side_effect=[
        CompletedProcess(args=["mdevctl", "list", "--defined"], returncode=0,
                         stdout="mdev-1 0000:3b:00.4 nvidia-475 auto (active)\n", stderr=""),
        CompletedProcess(args=["mdevctl", "stop"], returncode=1, stdout="", stderr="busy"),
    ])
    def test_destroy_all_stops_before_destroying_mig(
        self, run_cmd, _find_gpu, _active_status, _migs
    ):
        result = MIGManager.destroy_mig("0", destroy_all=True)

        self.assertEqual(result["code"], "mdev_stop_failed")
        self.assertEqual(result["failed_stage"], "stop")
        self.assertEqual(run_cmd.call_count, 2)

    @patch("modules.mig_manager.run_cmd")
    def test_creation_rollback_removes_only_new_mdev_and_gi(self, run_cmd):
        run_cmd.side_effect = [
            CompletedProcess(args=["mdevctl", "stop"], returncode=0, stdout="", stderr=""),
            CompletedProcess(args=["mdevctl", "undefine"], returncode=0, stdout="", stderr=""),
            CompletedProcess(args=["nvidia-smi", "-dci"], returncode=0, stdout="", stderr=""),
            CompletedProcess(args=["nvidia-smi", "-dgi"], returncode=0, stdout="", stderr=""),
        ]

        result = MIGManager._rollback_created_resources(
            "0", [{"mdev_uuid": "new-mdev"}], [7]
        )

        self.assertFalse(result["failed"])
        self.assertEqual(result["mdevs"], [{
            "uuid": "new-mdev",
            "status": "success",
            "stop_return_code": 0,
            "undefine_return_code": 0,
        }])
        self.assertEqual(result["gpu_instances"][0]["gi_id"], 7)
        self.assertEqual(result["gpu_instances"][0]["status"], "success")
        self.assertEqual(run_cmd.call_args_list[0].args[0], ["mdevctl", "stop", "-u", "new-mdev"])
        self.assertEqual(run_cmd.call_args_list[3].args[0], ["nvidia-smi", "mig", "-dgi", "-gi", "7", "-i", "0"])

    @patch("modules.mig_manager.run_cmd", return_value=CompletedProcess(
        args=["nvidia-smi"], returncode=1, stdout="", stderr="busy"
    ))
    def test_creation_rollback_preserves_gi_when_ci_cleanup_fails(self, run_cmd):
        result = MIGManager._rollback_created_resources("0", [], [7])

        self.assertTrue(result["failed"])
        self.assertEqual(result["gpu_instances"][0]["failed_stage"], "destroy_compute_instance")
        self.assertEqual(run_cmd.call_count, 1)

    @patch("modules.mig_manager.run_cmd", return_value=CompletedProcess(
        args=["mdevctl", "stop"], returncode=1, stdout="", stderr="busy"
    ))
    def test_creation_rollback_does_not_undefine_mdev_when_stop_fails(self, run_cmd):
        result = MIGManager._rollback_created_resources(
            "0", [{"mdev_uuid": "new-mdev"}], []
        )

        self.assertTrue(result["failed"])
        self.assertEqual(result["mdevs"][0]["failed_stage"], "stop")
        self.assertEqual(run_cmd.call_count, 1)

    @patch("modules.mig_manager.GPUInfoManager.find_gpu", return_value={"bus_id": "0000:3b:00.0", "index": 0})
    def test_destroy_requires_exactly_one_target(self, _find_gpu):
        result = MIGManager.destroy_mig("0")

        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
