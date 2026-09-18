import json
import os
import sys
import unittest
from argparse import Namespace
from io import StringIO
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from cli import handle_status


class StatusCommandTests(unittest.TestCase):
    @patch("cli.GPUInfoManager.get_mig_instances_status", return_value=([], True))
    @patch("cli.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("cli.GPUInfoManager.get_all_gpus_result", return_value={
        "status": "success",
        "gpus": [{
            "index": 0, "bus_id": "00000000:3b:00.0", "model": "NVIDIA A100",
            "mig_mode": "Disabled"
        }],
    })
    def test_get_matches_short_pci_domain_notation(
        self, _query, _mdevs, _migs
    ):
        output = StringIO()
        with patch("sys.stdout", output):
            result = handle_status(Namespace(gpu="0000:3b:00.0", output="json"))

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["gpu_nodes"][0]["index"], 0)
        self.assertEqual(result["gpu_nodes"][0]["mdev_usage_summary"], {
            "free": 0, "in_use": 0, "unknown": 0
        })
        self.assertTrue(result["gpu_nodes"][0]["safe_for_mdev_delete"])

    @patch("cli.GPUInfoManager.get_all_gpus_result", return_value={
        "status": "error",
        "code": "gpu_query_failed",
        "gpus": [],
        "message": "driver unavailable",
    })
    def test_get_propagates_gpu_query_failure(self, _query):
        output = StringIO()
        with patch("sys.stdout", output):
            result = handle_status(Namespace(gpu="all", output="json"))

        self.assertEqual(result["status"], "error")
        self.assertEqual(result["code"], "gpu_query_failed")
        self.assertEqual(json.loads(output.getvalue())["code"], "gpu_query_failed")

    @patch("cli.GPUInfoManager.get_mig_instances_status", return_value=([], True))
    @patch("cli.GPUInfoManager.get_active_mdevs_status", return_value=([], False))
    @patch("cli.GPUInfoManager.get_all_gpus_result", return_value={
        "status": "success",
        "gpus": [{
            "index": 0, "bus_id": "0000:3b:00.0", "model": "NVIDIA A100",
            "mig_mode": "Disabled"
        }],
    })
    def test_get_exposes_incomplete_mdev_state(
        self, _query, _mdevs, _migs
    ):
        output = StringIO()
        with patch("sys.stdout", output):
            result = handle_status(Namespace(gpu="all", output="json"))

        payload = json.loads(output.getvalue())
        self.assertFalse(result["gpu_nodes"][0]["mdev_state_known"])
        self.assertFalse(payload["gpu_nodes"][0]["mdev_state_known"])
        self.assertTrue(payload["warnings"])
        self.assertEqual(payload["gpu_nodes"][0]["mdev_devices"], [])
        self.assertFalse(payload["gpu_nodes"][0]["safe_for_mdev_delete"])

    @patch("cli.GPUInfoManager.get_vgpu_mdev_mapping_status", return_value=(
        {"mdev-1": {"gpu_instance_id": 3, "vm_name": "vm-a"}}, True
    ))
    @patch("cli.GPUInfoManager.get_mig_instances_status", return_value=([], True))
    @patch("cli.GPUInfoManager.get_active_mdevs_status", return_value=([
        {"uuid": "mdev-1", "used_by_vm": "vm-a", "vm_mapping_known": True}
    ], True))
    @patch("cli.GPUInfoManager.get_all_gpus_result", return_value={
        "status": "success",
        "gpus": [{
            "index": 1, "bus_id": "0000:d8:00.0", "model": "NVIDIA A100",
            "mig_mode": "Enabled"
        }],
    })
    def test_get_exposes_vgpu_gi_mapping(
        self, _query, _mdevs, _migs, _vgpu_map
    ):
        output = StringIO()
        with patch("sys.stdout", output):
            handle_status(Namespace(gpu="all", output="json"))

        mdev = json.loads(output.getvalue())["gpu_nodes"][0]["mdev_devices"][0]
        self.assertEqual(mdev["gpu_instance_id"], 3)
        self.assertEqual(mdev["vgpu_vm_name"], "vm-a")
        self.assertEqual(mdev["usage_state"], "in_use")
        node = json.loads(output.getvalue())["gpu_nodes"][0]
        self.assertEqual(node["mdev_usage_summary"]["in_use"], 1)
        self.assertFalse(node["safe_for_mdev_delete"])

    @patch("cli.GPUInfoManager.get_mig_instances_status", return_value=([], False))
    @patch("cli.GPUInfoManager.get_active_mdevs_status", return_value=([], True))
    @patch("cli.GPUInfoManager.get_all_gpus_result", return_value={
        "status": "success",
        "gpus": [{
            "index": 1, "bus_id": "0000:d8:00.0", "model": "NVIDIA A100",
            "mig_mode": "Enabled"
        }],
    })
    def test_get_exposes_unknown_mig_state(
        self, _query, _mdevs, _migs
    ):
        output = StringIO()
        with patch("sys.stdout", output):
            result = handle_status(Namespace(gpu="all", output="json"))

        payload = json.loads(output.getvalue())
        self.assertFalse(result["gpu_nodes"][0]["mig_state_known"])
        self.assertFalse(payload["gpu_nodes"][0]["mig_state_known"])
        self.assertTrue(payload["warnings"])


if __name__ == "__main__":
    unittest.main()
