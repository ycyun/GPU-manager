# GPU-manager 운영 Runbook

## 1. 작업 전 확인

변경 작업은 대상 호스트에서 다음 순서로 수행한다.

```bash
gpu-manager get --gpu <GPU_ID> --output json
gpu-manager profiles --gpu <GPU_ID> --output json
gpu-manager doctor --output json
```

다음 조건을 모두 만족할 때만 MDEV/MIG 생성·삭제를 진행한다.

- `status`가 `success`이다.
- 대상 GPU의 `mdev_state_known`와 `mig_state_known`이 `true`이다.
- 대상 MDEV의 `vm_mapping_known`이 `true`이다.
- 삭제 대상 MDEV의 `used_by_vm`이 `null`이다.
- targeted MIG 작업은 MDEV-GI 매핑이 확인된 경우에만 수행한다.
- capacity와 `available_instances`가 요청 수량 이상이다.

상태가 불명확하거나 VM 매핑이 실패하면 작업을 중단한다. `used_by_vm: null`은 VM 매핑 조회가 성공한 경우에만 미사용으로 해석한다.
자동화 호출자는 `mdev_devices[].usage_state`와 `mdev_usage_summary`를 우선 사용한다. `safe_for_mdev_delete`가 `true`여도 defined-only MDEV는 작업 시점에 별도 검사되므로, 작업 응답의 최종 상태를 함께 확인한다.

## 2. 생성

```bash
gpu-manager create --gpu <GPU_ID> --profile "<PROFILE>" --count <N> --persistent --output json
```

응답에서 `status`, `mdev_uuid`, `target_vf_pci`, `created_gi_ids`, `reused_gi_ids`를 기록한다. `status`가 `success`가 아니면 새로 생성된 리소스와 rollback 결과를 확인하고 추가 생성·삭제를 반복하지 않는다.

생성 후 다음을 재조회한다.

```bash
gpu-manager get --gpu <GPU_ID> --output json
mdevctl list --defined
nvidia-smi mig -lgi -i <GPU_INDEX>
```

## 3. 미사용 리소스 삭제

개별 MDEV는 `get`에서 확인한 `used_by_vm: null` UUID만 지정한다.

```bash
gpu-manager delete --uuid <MDEV_UUID> --output json
```

MIG GI를 삭제할 때는 매핑된 MDEV가 모두 미사용인지 확인한다. 매핑이 불명확하면 CLI가 `mdev_gi_mapping_unknown`으로 중단하는 것이 정상이다.

```bash
gpu-manager mig destroy --gpu <GPU_ID> --gi-id <GI_ID> --output json
```

`delete --all`과 `reset`은 GPU 단위 전체 정리 작업이다. VM 사용 중 MDEV가 하나라도 있으면 실행하지 않으며, `--all` 대상이 여러 GPU이면 모든 대상의 상태 사전검증이 끝난 뒤에만 변경을 시작한다.

## 4. 실패 및 복구

| 실패 단계 | 우선 확인 | 복구 원칙 |
|---|---|---|
| GPU/MDEV/MIG 조회 | `get` 응답의 `*_state_known`, stderr | 상태가 정상화될 때까지 destructive 작업 보류 |
| `mdevctl stop` | UUID, VM 매핑, libvirt 상태 | stop 실패 시 undefine하지 않음 |
| `mdevctl undefine` | persistent 정의와 parent VF | 정의가 남은 상태를 결과에 기록하고 재시도 전 상태 재조회 |
| MIG `-dci` | 해당 GI의 CI 및 MDEV 점유 | CI 실패 시 `-dgi` 실행 금지 |
| MIG `-dgi` | 대상 GI ID와 남은 MDEV | 실패한 GI와 정리된 UUID를 기록하고 수동 판단 |
| create rollback | `failed_stage`, rollback 목록 | 새로 만든 리소스만 rollback하고 기존 리소스는 보존 |

복구 후에는 반드시 `get --output json`으로 다음 불변조건을 확인한다.

- VM 사용 중 MDEV UUID와 연결 대상이 변경되지 않았다.
- MIG GI/CI 수와 profile이 의도한 값이다.
- `mdev_state_known`와 `mig_state_known`이 `true`이다.
- persistent MDEV는 `mdevctl list --defined`와 sysfs에 일관되게 존재한다.

## 5. 동시성 및 증적

동일 GPU 작업은 내부 lock으로 직렬화된다. 각 작업의 JSON 전체를 `request_id`, 호스트명, 실행 시각과 함께 보관한다. timeout 또는 `partial_failure`가 발생하면 같은 명령을 즉시 재실행하지 말고 상태 조회부터 수행한다.
