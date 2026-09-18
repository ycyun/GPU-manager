# 호스트 테스트 결과 수집 형식

## 목적

gpu1, gpu2, gpu3에서 동일한 형식으로 read-only baseline과 lifecycle 결과를 수집한다. 원본 JSON은 수정하지 않고 저장하며, 요약은 원본의 `request_id`를 참조한다.

## 파일 규칙

```text
evidence/<date>/<host>/<request_id>-get.json
evidence/<date>/<host>/<request_id>-profiles.json
evidence/<date>/<host>/<request_id>-doctor.json
evidence/<date>/<host>/<request_id>-lifecycle.json
```

## 필수 요약 필드

```json
{
  "schema_version": "1.0",
  "collected_at": "<ISO-8601>",
  "host": "gpu1",
  "operation": "get",
  "request_id": "<UUID>",
  "exit_code": 0,
  "status": "success",
  "gpu_count": 2,
  "gpus": [
    {
      "index": 0,
      "bus_id": "<PCI-BDF>",
      "model": "<observed value>",
      "mig_mode": "Disabled",
      "mdev_count": 0,
      "mig_count": 0,
      "mdev_state_known": true,
      "mig_state_known": true,
      "mdev_gi_mapping_known": true,
      "mdev_usage_summary": {"free": 0, "in_use": 0, "unknown": 0},
      "safe_for_mdev_delete": true,
      "safe_for_mig_targeted_delete": true,
      "used_mdevs": [],
      "free_mdevs": []
    }
  ]
}
```

`model`, driver, profile, VM 이름과 UUID는 명령 결과에서 관측한 값만 기록한다. 확인할 수 없는 값은 `null` 또는 `unknown`으로 남기며 추정하지 않는다.

## Lifecycle 추가 필드

```json
{
  "operation": "mdev_create",
  "host": "gpu2",
  "target_gpu": "1",
  "precondition": {
    "selected_uuid": "<UUID>",
    "used_by_vm": null,
    "mdev_state_known": true,
    "mig_state_known": true
  },
  "command_results": [
    {
      "stage": "delete",
      "status": "success",
      "return_code": 0
    },
    {
      "stage": "create",
      "status": "success",
      "return_code": 0
    }
  ],
  "postcondition": {
    "mdev_count": 3,
    "mig_count": 3,
    "all_selected_mdevs_unused": true,
    "state_known": true
  }
}
```

## 판정 규칙

- `exit_code != 0`이면 실패로 기록한다.
- `status`가 `partial_failure`이면 성공으로 집계하지 않는다.
- `used_by_vm`이 문자열이면 보호 리소스로 기록한다.
- `used_by_vm: null`은 `vm_mapping_known: true`일 때만 미사용으로 집계한다.
- precondition과 postcondition 중 하나라도 누락되면 lifecycle 결과를 미검증으로 기록한다.
