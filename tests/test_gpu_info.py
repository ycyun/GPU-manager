import os
import sys
import unittest
from unittest.mock import patch
from subprocess import CompletedProcess

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from modules.gpu_info import GPUInfoManager


class GPUInfoTests(unittest.TestCase):
    def test_normalize_and_match_pci_ignores_function_but_requires_domain(self):
        self.assertEqual(GPUInfoManager.normalize_pci("3b:00.0"), "0000:3b:00.0")
        self.assertTrue(GPUInfoManager.match_pci("0000:3b:00.4", "00000000:3b:00.0"))
        self.assertFalse(GPUInfoManager.match_pci("0000:4b:00.4", "00000000:3b:00.0"))
        self.assertFalse(GPUInfoManager.match_pci("0001:3b:00.4", "0000:3b:00.0"))

    @patch("modules.gpu_info.os.listdir", side_effect=[
        ["0000:3b:00.4"], ["mdev-existing"]
    ])
    @patch("modules.gpu_info.os.path.exists", return_value=True)
    def test_find_sysfs_mdev_dir_does_not_fallback_to_occupied_vf(self, _exists, _listdir):
        result = GPUInfoManager.find_sysfs_mdev_dir("0000:3b:00.0")

        self.assertIsNone(result)

    @patch("modules.gpu_info.GPUInfoManager.get_mdev_vm_mapping_status", return_value=({}, True))
    @patch("modules.gpu_info.GPUInfoManager.get_defined_mdevs_status", return_value=({}, True))
    @patch("modules.gpu_info.os.listdir", side_effect=[
        ["0000:3b:00.4"], OSError("VF disappeared")
    ])
    @patch("modules.gpu_info.os.path.exists", return_value=True)
    def test_active_mdev_snapshot_skips_vf_that_disappears(
        self, _exists, _listdir, _defined, _mapping
    ):
        result = GPUInfoManager.get_active_mdevs("0000:3b:00.0")

        self.assertEqual(result, [])

    @patch("modules.gpu_info.GPUInfoManager.get_mdev_vm_mapping_status", return_value=({}, True))
    @patch("modules.gpu_info.GPUInfoManager.get_defined_mdevs_status", return_value=({}, True))
    @patch("modules.gpu_info.os.listdir", side_effect=[
        ["0000:3b:00.4"], OSError("VF disappeared")
    ])
    @patch("modules.gpu_info.os.path.exists", return_value=True)
    def test_active_mdev_status_marks_incomplete_snapshot(
        self, _exists, _listdir, _defined, _mapping
    ):
        result, known = GPUInfoManager.get_active_mdevs_status("0000:3b:00.0")

        self.assertEqual(result, [])
        self.assertFalse(known)

    @patch("modules.gpu_info.GPUInfoManager.find_gpu", return_value={"index": 1})
    @patch("modules.gpu_info.run_cmd")
    def test_vgpu_query_parses_mdev_to_gi_mapping(self, run_cmd, _find_gpu):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi", "vgpu", "-q"],
            returncode=0,
            stdout=(
                "GPU 00000000:D8:00.0\n"
                "    vGPU ID                          : 123\n"
                "        VM Name                       : vm-a\n"
                "        MDEV UUID                    : abcdef01-2345-6789-abcd-ef0123456789\n"
                "        GPU Instance ID                : 3\n"
            ),
            stderr="",
        )

        mapping, known = GPUInfoManager.get_vgpu_mdev_mapping_status("0000:d8:00.0")

        self.assertTrue(known)
        self.assertEqual(mapping["abcdef01-2345-6789-abcd-ef0123456789"]["gpu_instance_id"], 3)
        self.assertEqual(mapping["abcdef01-2345-6789-abcd-ef0123456789"]["vm_name"], "vm-a")

    @patch("modules.gpu_info.run_cmd", side_effect=OSError("nvidia-smi unavailable"))
    def test_vgpu_query_failure_returns_unknown_mapping(self, _run_cmd):
        mapping, known = GPUInfoManager.get_vgpu_mdev_mapping_status("0000:d8:00.0")

        self.assertEqual(mapping, {})
        self.assertFalse(known)

    @patch("modules.gpu_info.GPUInfoManager.find_gpu", return_value={"index": 1})
    @patch("modules.gpu_info.run_cmd")
    def test_mig_query_failure_returns_unknown_snapshot(self, run_cmd, _find_gpu):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi", "mig", "-lgi", "-i", "1"],
            returncode=1,
            stdout="",
            stderr="query failed",
        )

        instances, known = GPUInfoManager.get_mig_instances_status("0000:d8:00.0")

        self.assertEqual(instances, [])
        self.assertFalse(known)

    @patch("modules.gpu_info.GPUInfoManager.find_gpu", return_value={"index": 1})
    @patch("modules.gpu_info.run_cmd", side_effect=[
        CompletedProcess(
            args=["nvidia-smi", "mig", "-lgi", "-i", "1"],
            returncode=0,
            stdout="|   1  MIG 2g.10gb           14        5          0:2     |\n",
            stderr="",
        ),
        CompletedProcess(
            args=["nvidia-smi", "mig", "-lci", "-i", "1"],
            returncode=1,
            stdout="",
            stderr="query failed",
        ),
    ])
    def test_ci_query_failure_marks_mig_snapshot_unknown(self, run_cmd, _find_gpu):
        instances, known = GPUInfoManager.get_mig_instances_status("0000:d8:00.0")

        self.assertEqual(instances[0]["gpu_instance_id"], 5)
        self.assertFalse(known)

    @patch("modules.gpu_info.GPUInfoManager.find_gpu", return_value={
        "index": 0, "mig_mode": "Enabled"
    })
    @patch("modules.gpu_info.run_cmd")
    def test_disabled_mig_query_empty_state_is_known(self, run_cmd, _find_gpu):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi", "mig", "-lgi", "-i", "0"],
            returncode=0,
            stdout="No GPU instances found: Not Found",
            stderr="",
        )

        instances, known = GPUInfoManager.get_mig_instances_status("0000:3b:00.0")

        self.assertEqual(instances, [])
        self.assertTrue(known)

    @patch("modules.gpu_info.GPUInfoManager.get_mig_compute_instances", return_value=[])
    @patch("modules.gpu_info.GPUInfoManager.find_gpu", return_value={"index": 1})
    @patch("modules.gpu_info.run_cmd")
    def test_mig_table_parser_extracts_profile_and_gi_id(
        self, run_cmd, _find_gpu, _compute_instances
    ):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi", "mig", "-lgi", "-i", "1"],
            returncode=0,
            stdout="|   1  MIG 2g.10gb           14        5          0:2     |\n",
            stderr="",
        )

        instances, known = GPUInfoManager.get_mig_instances_status("0000:d8:00.0")

        self.assertTrue(known)
        self.assertEqual(instances[0]["gpu_instance_id"], 5)
        self.assertEqual(instances[0]["mig_profile"], "2g.10gb")

    @patch("modules.gpu_info.GPUInfoManager.get_mig_compute_instances", return_value=[])
    @patch("modules.gpu_info.GPUInfoManager.find_gpu", return_value={"index": 1})
    @patch("modules.gpu_info.run_cmd")
    def test_mig_table_parser_marks_unrecognized_instance_unknown(
        self, run_cmd, _find_gpu, _compute_instances
    ):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi", "mig", "-lgi", "-i", "1"],
            returncode=0,
            stdout="|   1  MIG 2g.10gb malformed |\n",
            stderr="",
        )

        instances, known = GPUInfoManager.get_mig_instances_status("0000:d8:00.0")

        self.assertEqual(instances, [])
        self.assertFalse(known)

    @patch("modules.gpu_info.GPUInfoManager.get_mdev_vm_mapping_status", return_value=({}, True))
    @patch("modules.gpu_info.GPUInfoManager.get_defined_mdevs_status", return_value=({
        "abcdef01-2345-6789-abcd-ef0123456789": {
            "persistent": True, "type_id": "nvidia-471"
        }
    }, True))
    @patch("modules.gpu_info.os.listdir", side_effect=[
        ["0000:3b:00.4"], ["abcdef01-2345-6789-abcd-ef0123456789"]
    ])
    @patch("modules.gpu_info.os.path.exists", side_effect=[True, False, False])
    def test_active_mdev_uses_defined_type_when_sysfs_type_is_missing(
        self, _exists, _listdir, _defined, _mapping
    ):
        result, known = GPUInfoManager.get_active_mdevs_status("0000:3b:00.0")

        self.assertTrue(known)
        self.assertEqual(result[0]["type_id"], "nvidia-471")

    @patch("modules.gpu_info.GPUInfoManager.get_mdev_vm_mapping_status", return_value=({}, True))
    @patch("modules.gpu_info.GPUInfoManager.get_defined_mdevs_status", return_value=({}, False))
    @patch("modules.gpu_info.os.listdir", side_effect=[
        ["0000:3b:00.4"], ["abcdef01-2345-6789-abcd-ef0123456789"]
    ])
    @patch("modules.gpu_info.os.path.exists", return_value=True)
    def test_defined_mdev_query_failure_marks_snapshot_unknown(
        self, _exists, _listdir, _defined, _mapping
    ):
        result, known = GPUInfoManager.get_active_mdevs_status("0000:3b:00.0")

        self.assertFalse(known)
        self.assertEqual(result[0]["used_by_vm"], None)

    @patch("modules.gpu_info.run_cmd")
    def test_defined_mdev_query_nonzero_returns_unknown(self, run_cmd):
        run_cmd.return_value = CompletedProcess(
            args=["mdevctl", "list", "--defined"],
            returncode=1,
            stdout="",
            stderr="permission denied",
        )

        result, known = GPUInfoManager.get_defined_mdevs_status()

        self.assertEqual(result, {})
        self.assertFalse(known)

    @patch("modules.gpu_info.run_cmd")
    def test_get_all_gpus_parses_na_values(self, run_cmd):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout="0, 0000:3b:00.0, NVIDIA A100, N/A, N/A, 250, 40960, 0, 40960, Enabled\n",
            stderr="",
        )

        gpu = GPUInfoManager.get_all_gpus()[0]

        self.assertEqual(gpu["index"], 0)
        self.assertIsNone(gpu["temperature_c"])
        self.assertEqual(gpu["power_draw_w"], 0)
        self.assertEqual(gpu["power_limit_w"], 250)
        self.assertEqual(gpu["mig_mode"], "Enabled")

    @patch("modules.gpu_info.run_cmd")
    def test_get_all_gpus_uses_csv_quoting_and_keeps_unknown_values_null(self, run_cmd):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi"],
            returncode=0,
            stdout='0, 0000:3b:00.0, "NVIDIA, A100", N/A, 10.5, N/A, , 1, 2, Disabled\n',
            stderr="",
        )

        gpu = GPUInfoManager.get_all_gpus()[0]

        self.assertEqual(gpu["model"], "NVIDIA, A100")
        self.assertIsNone(gpu["temperature_c"])
        self.assertEqual(gpu["power_draw_w"], 10)
        self.assertIsNone(gpu["power_limit_w"])
        self.assertIsNone(gpu["total_memory_mb"])

    @patch("modules.gpu_info.run_cmd")
    def test_get_all_gpus_does_not_return_fake_hardware_on_command_failure(self, run_cmd):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi"], returncode=1, stdout="", stderr="driver unavailable"
        )

        self.assertEqual(GPUInfoManager.get_all_gpus(), [])

    @patch("modules.gpu_info.run_cmd")
    def test_detailed_gpu_query_distinguishes_command_failure(self, run_cmd):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi"], returncode=1, stdout="", stderr="driver unavailable"
        )

        result = GPUInfoManager.get_all_gpus_result()

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "gpu_query_failed")
        self.assertEqual(result["gpus"], [])

    @patch("modules.gpu_info.run_cmd")
    def test_detailed_gpu_query_distinguishes_empty_output(self, run_cmd):
        run_cmd.return_value = CompletedProcess(
            args=["nvidia-smi"], returncode=0, stdout="", stderr=""
        )

        result = GPUInfoManager.get_all_gpus_result()

        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["code"], "no_gpu_detected")


if __name__ == "__main__":
    unittest.main()
