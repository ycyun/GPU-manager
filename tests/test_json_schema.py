import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gpu-manager"))

from formatters.json_formatter import JsonFormatter


class JsonSchemaTests(unittest.TestCase):
    @patch.dict(os.environ, {"GPU_MANAGER_REQUEST_ID": "req-test-1"})
    def test_success_response_has_common_envelope_and_legacy_fields(self):
        payload = json.loads(JsonFormatter().format_action_result({
            "status": "success", "command": "mdev_create", "mdev_uuid": "u1"
        }))

        self.assertEqual(payload["schema_version"], "1.0")
        self.assertEqual(payload["operation"], "mdev_create")
        self.assertEqual(payload["request_id"], "req-test-1")
        self.assertEqual(payload["result"]["mdev_uuid"], "u1")
        self.assertEqual(payload["mdev_uuid"], "u1")
        self.assertNotIn("error", payload)

    def test_error_response_has_structured_error(self):
        payload = json.loads(JsonFormatter().format_action_result({
            "status": "error", "code": "gpu_lock_timeout", "message": "busy"
        }))

        self.assertEqual(payload["error"], {
            "code": "gpu_lock_timeout",
            "message": "busy",
            "retryable": True,
        })
        self.assertEqual(payload["result"], {})

