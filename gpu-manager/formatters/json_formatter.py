import json
import os
import uuid
from .base import BaseFormatter

class JsonFormatter(BaseFormatter):
    def __init__(self, pretty: bool = False):
        self.pretty = pretty

    def _to_json(self, data: dict, operation: str) -> str:
        status = data.get("status", "success")
        envelope = dict(data)
        envelope.update({
            "schema_version": "1.0",
            "operation": data.get("operation", operation),
            "request_id": os.environ.get("GPU_MANAGER_REQUEST_ID", str(uuid.uuid4())),
            "status": status,
        })
        if status in ("success", "ok"):
            envelope["result"] = dict(data)
            envelope.pop("error", None)
        else:
            nested_error = data.get("error") if isinstance(data.get("error"), dict) else {}
            code = nested_error.get("code") or data.get("code")
            message = nested_error.get("message") or data.get("message")
            if isinstance(data.get("error"), dict):
                code = code or data["error"].get("code")
                message = message or data["error"].get("message")
            envelope["error"] = {
                "code": code or "operation_failed",
                "message": message or "Operation failed.",
                "retryable": (code or "").endswith(("_timeout", "_unavailable")),
            }
            envelope["result"] = {
                key: value for key, value in data.items()
                if key not in {"status", "message", "code", "error"}
            }
        if self.pretty:
            return json.dumps(envelope, indent=2, ensure_ascii=False)
        return json.dumps(envelope, ensure_ascii=False)

    def format_status(self, data: dict) -> str:
        return self._to_json(data, "status")

    def format_profiles(self, data: dict) -> str:
        return self._to_json(data, "profiles")

    def format_action_result(self, data: dict) -> str:
        return self._to_json(data, data.get("command", "action"))
