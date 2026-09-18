# gpu1/gpu2/gpu3 호스트 Baseline

수집일: 2026-09-04

## 공통 상태

| 호스트 | GPU 모델 | NVIDIA driver | mdevctl | `/sys/class/mdev_bus` | `nvidia_vgpu_vfio` | mold-agent |
|---|---|---|---|---|---|---|
| gpu1 | NVIDIA A100-PCIE-40GB x2 | 580.159.01 | 1.3.0 | present, VF 32 | loaded | active |
| gpu2 | NVIDIA A100-PCIE-40GB x2 | 580.159.01 | 1.3.0 | present, VF 32 | loaded | active |
| gpu3 | NVIDIA A100-PCIE-40GB x2 | 580.159.01 | 1.3.0 | present, VF 16 | loaded | active |

`nvidia-vgpu-mgr`와 `nvidia-persistenced`는 세 호스트 모두 active였습니다. `nvidia-vgpud`는 세 호스트 모두 inactive였으며, 현재 vGPU manager 서비스가 active인 상태와 함께 기록합니다.

현재 소스의 `get --output json`과 `profiles --output json`을 세 호스트의 임시 실행 경로에서 확인한 결과 모두 `schema_version: 1.0`, exit `0`을 반환했습니다. 모든 GPU에서 `mdev_state_known: true`, `mig_state_known: true`를 확인했습니다. 활성 profile의 `available_instances`는 확인된 VF에서 0으로 표시됐으며, 기존 active MDEV와 hardware MIG가 남은 capacity를 소진한 상태와 일치합니다.

`gpu2` GPU1은 free MDEV 3개와 free MIG GI 3개만 확인된 상태에서 lifecycle smoke test를 수행했습니다. `mig destroy --all`, raw MIG `2g.10gb` 1개 생성, `get`으로 GI 5/CI 0 확인, 다시 destroy-all을 수행한 뒤 동일 profile의 persistent MDEV 3개를 재생성했습니다. 최종 `get`에서 MIG GI 3/4/5와 MDEV 3개, 모두 `used_by_vm: null`, `mdev_state_known: true`, `mig_state_known: true`를 확인했습니다. 재생성된 MDEV UUID는 새로 발급되었으며, 이는 UUID 보존이 아닌 profile/수량/상태 복구 검증입니다.

## GPU별 MIG 상태

| 호스트 | GPU 0 | GPU 1 |
|---|---|---|
| gpu1 | MIG Disabled, `00000000:3B:00.0` | MIG Enabled, `00000000:D8:00.0` |
| gpu2 | MIG Disabled, `00000000:3B:00.0` | MIG Enabled, `00000000:D8:00.0` |
| gpu3 | MIG Disabled, `00000000:3B:00.0` | MIG Disabled, `00000000:D8:00.0` |

세 호스트의 GPU 모델과 driver version은 일치합니다. GPU별 MDEV 점유, GI/CI, VM 매핑은 read-only `gpu-manager get --output json` 결과를 별도 evidence로 사용했습니다. 단, gpu2 GPU1에는 별도 lifecycle smoke test가 수행되었고 최종 상태는 위 기록과 같이 복구되었습니다.

## 수집 한계

현재 driver의 `nvidia-smi --query-gpu`는 `cuda_version` 필드를 지원하지 않았고, 전체 `nvidia-smi` 헤더에서도 CUDA Version이 `N/A`로 표시됐습니다. 따라서 CUDA 버전은 확인 불가로 보존하며 임의의 버전을 기록하지 않습니다.
