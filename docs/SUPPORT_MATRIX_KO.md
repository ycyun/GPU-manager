# 지원 환경 매트릭스

## 현재 검증 환경

다음 값은 2026-09-04에 `gpu1`, `gpu2`, `gpu3`에서 직접 확인한 baseline이다.

| 항목 | gpu1 | gpu2 | gpu3 |
|---|---|---|---|
| GPU | NVIDIA A100-PCIE-40GB x2 | NVIDIA A100-PCIE-40GB x2 | NVIDIA A100-PCIE-40GB x2 |
| NVIDIA driver | 580.159.01 | 580.159.01 | 580.159.01 |
| `mdevctl` | 1.3.0 | 1.3.0 | 1.3.0 |
| `nvidia-vgpu-mgr` service | active | active | active |
| `nvidia-persistenced` service | active | active | active |
| `nvidia-vgpud` service | inactive | inactive | inactive |
| `baseos`/`appstream` | enabled | enabled | enabled |

vGPU manager 패키지의 독립적인 버전 문자열은 현재 호스트 명령 결과에서 확인되지 않았으므로 driver 버전으로 대체하지 않는다. 이후 패키지 또는 vendor metadata에서 확인되면 별도 열로 추가한다.

세 호스트의 동일 GPU VF profile을 read-only sysfs 조회로 비교한 결과 `type_id`, profile name, capacity 의미가 일치했다. 따라서 현재 구현은 GPU 단위로 동일 `type_id`를 집계하며, VF별 profile 차이가 관측되는 환경에서는 parent VF를 profile key에 포함해야 한다.

## 지원 판정

- **검증됨**: 위 환경에서 `get`, `profiles`, MDEV create/delete, MIG lifecycle 및 안전성 테스트가 통과한 조합
- **부분 검증**: 특정 GPU mode 또는 profile만 실제 lifecycle을 수행한 조합
- **미검증**: driver, GPU 세대, vGPU manager 버전이 위 baseline과 다른 조합

버전이 다른 호스트에서 destructive 작업을 수행하기 전에는 `doctor`, read-only `get`, read-only `profiles`를 먼저 실행하고, 결과 JSON을 [호스트 테스트 결과 형식](HOST_TEST_RESULT_SCHEMA_KO.md)에 따라 보관한다.

## 버전 변경 시 필수 회귀 항목

1. `nvidia-smi` CSV GPU 조회와 MIG GI/CI parser
2. `mdevctl list`, `define`, `start`, `stop`, `undefine`
3. `nvidia-smi vgpu -q` MDEV/VM 매핑
4. sysfs `mdev_supported_types` capacity와 `available_instances`
5. VM 사용 중 MDEV 보호 및 rollback
6. gpu1~gpu3 중 하나 이상의 free 리소스 lifecycle smoke test
