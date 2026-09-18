# GPU-Manager Complete Reference & Architecture Manual (v2.0)

`gpu-manager`는 NVIDIA A100 GPU 환경(Linux KVM 가상화)에서 **Standard vGPU**와 **MIG(Multi-Instance GPU)** 모드를 원스톱으로 제어하고, mdev(mediated device) 디바이스 생성/파괴 및 KVM VFIO 준비 상태를 자동으로 관리하는 고성능 GPU 가상화 관리 CLI 툴입니다.

---

## 1. 사전 준비 작업 및 자동 점검 (Prerequisites & Doctor System)

`gpu-manager`는 호스트 가상화 환경의 8대 필수 사전 설정을 자동으로 진단하는 **`gpu-manager doctor`** (또는 `check`) 및 자동 조치 엔진 **`gpu-manager doctor --fix --yes`**를 내장하고 있습니다. 변경 없이 조치 계획만 확인하려면 **`gpu-manager doctor --fix --dry-run`**을 사용합니다.

JSON 출력에는 `schema_version`, `operation`, `request_id`, `status`가 공통으로 포함됩니다. 성공 응답은 `result`, 실패 응답은 `error`(`code`, `message`, `retryable`)를 사용하며, 기존 최상위 필드는 호환성을 위해 당분간 함께 제공합니다. 외부 자동화에서는 envelope 내부 필드 사용을 권장합니다.

### (1) 8대 사전 환경 점검 항목
1. **BIOS & 커널 IOMMU 가상화**: `/proc/cmdline` 내 `intel_iommu=on` / `amd_iommu=on` 활성화 점검
2. **NVIDIA GRID vGPU Host Driver**: `nvidia-smi` 및 `/sys/class/mdev_bus/` 점검
3. **`mdevctl` 가상화 패키지**: `mdevctl` 설치 상태 점검
4. **NVIDIA Persistence Daemon**: `nvidia-persistenced` 서비스 활성화 점검
5. **NVIDIA VFIO 커널 모듈**: `nvidia-vgpu-vfio` 로드 점검 (`modprobe nvidia-vgpu-vfio`)
6. **모듈 자동 로드 설정**: `/etc/modules-load.d/nvidia-vgpu-vfio.conf` 점검
7. **vGPU Daemon 서비스**: `nvidia-vgpud` 및 `nvidia-vgpu-mgr` 서비스 점검
8. **SR-IOV 부팅 서비스**: `/etc/systemd/system/nvidia-sriov.service` 생성 및 enable 점검

패키지 관리자 탐지는 AbleStack 전용 `aspm`/`aspkg`를 우선합니다. `aspkg`는 `rpm`과 같은 패키지 조회 backend이고, `aspm`은 `dnf`/`yum`과 같은 저장소 설치 backend입니다. 일반 RPM 계열에서는 `dnf` 또는 `yum`을 사용하며, `rpm`만 발견된 경우에는 설치 backend가 아닌 조회 전용 환경으로 보고합니다.

### (2) Doctor 점검 및 자동 수리 사용법
```bash
# 호스트 가상화 사전 환경 8대 항목 일괄 진단
gpu-manager doctor
# 또는
gpu-manager check

# 미설정된 사전 항목(모듈 로드, conf 파일 작성, sriov 서비스 생성 등) 일괄 자동 수리
gpu-manager doctor --fix --yes
# 또는
gpu-manager check --fix
```


---

## 2. UNIX Standard Reference Header

```text
GPU-MANAGER(8)                 System Administration                 GPU-MANAGER(8)

NAME
       gpu-manager - NVIDIA A100 GPU KVM vGPU & MIG Management Utility

SYNOPSIS
       gpu-manager <COMMAND> [OPTIONS] [ARGUMENTS]

DESCRIPTION
       gpu-manager unified CLI tool manages NVIDIA A100 PCIe GPUs in Linux KVM environments.
       It supports dynamic mode switching (MIG, Standard vGPU, Direct Passthrough), one-stop mdev
       creation with persistent auto-binding (mdevctl --auto), target-based resource destruction,
       and real-time capacity diagnosis.

       It features dynamic shell completion (Tab) for Bash and Zsh shells.
```

---

## 3. Command Quick Reference Matrix

| 명령어 (Command) | 동등 축약 (Alias/Shortcut) | 설명 및 용도 | 주요 인자/플래그 |
| :--- | :--- | :--- | :--- |
| **`set`** | N/A | GPU 운영 모드 전환 (MIG, vGPU, Passthrough) | `--gpu <ID>`, `[mig\|vgpu\|passthrough]`, `--no-reset` |
| **`get`** | **`status`** | GPU 작동 모드, 하드웨어 상태, MDEV/MIG 점유 및 snapshot 신뢰성 종합 출력 | `--gpu <ID\|all>`, `--all`, `-o <format>` |
| **`create`** | `mig create`, `mdev create` | 하드웨어 MIG + vGPU mdev 원스톱 생성 및 기본 영구 자동 등록(`mdevctl --auto`) | `--gpu <ID>`, `--profile <NAME>`, `--count <N>`, `--uuid <UUID>` |
| **`delete`** | N/A | 특정 mdev UUID 핀포인트 삭제 또는 GPU별/전체 지정 삭제 | `--uuid <UUID>`, `--all`, `--gpu <ID>` |
| **`reset`** | **`delete --all`** | 노드 전체 또는 특정 GPU의 자원 전면 정밀 초기화 | `--gpu <ID>`, `--all` |
| **`profiles`** | N/A | 프로필별 Memory, Slices, Max 수량, REMAINING CAPACITY 가용 정보 출력 | `--gpu <ID\|all>`, `-o <format>` |
| **`completion`**| N/A | Bash/Zsh Shell Autocomplete 탭 완성 스크립트 출력 | `[bash\|zsh]` |
| **`mig`** | N/A | 레거시 MIG 세부 제어 서브커맨드 | `enable`, `disable`, `create`, `destroy` |
| **`vgpu`** | N/A | 레거시 Standard vGPU 세부 제어 서브커맨드 | `create`, `delete` |
| **`mdev`** | N/A | 레거시 Universal mdev 세부 제어 서브커맨드 | `create`, `delete` |

---

## 4. Core Commands Detail & Real-World Examples

### (1) `gpu-manager set` (GPU 모드 전환)
대상 GPU의 기존 자원(mdev 및 MIG 인스턴스)을 자동으로 정돈(Clean up)한 후 운영 모드를 안전하게 전환합니다.

- **구문**: `gpu-manager set --gpu <GPU_ID> [mig | vgpu | passthrough]`
- **예시 입력**:
  ```bash
  # GPU 1번을 MIG Mode Enabled로 전환 (GPU reset 기본 포함)
  gpu-manager set --gpu 1 mig

  # GPU 1번을 Standard vGPU 모드로 전환 (MIG Disabled)
  gpu-manager set --gpu 1 vgpu

  # GPU 1번을 VM Direct Passthrough 준비 모드로 전환 (VFIO 준비)
  gpu-manager set --gpu 1 passthrough
  ```

---

### (2) `gpu-manager get` / `gpu-manager status` (종합 상태 진단)
대상 GPU의 현재 운영 모드, 온도, 전력, VRAM 사용량, Slice 잔여량, active/defined MDEV 현황 및 MIG/MDEV snapshot 신뢰성을 종합 출력합니다. IOMMU, VFIO module, vGPU daemon, SR-IOV service readiness는 `doctor` 명령으로 별도 확인합니다.

- **구문**: `gpu-manager get [--gpu <GPU_ID> | --all]` (또는 `gpu-manager status`)
- **예시 입력**:
  ```bash
  # GPU 0번의 상세 진단 보고서 출력
  gpu-manager get --gpu 0

  # 전체 GPU 종합 진단 보고서를 JSON으로 출력
  gpu-manager get --all -o json-pretty
  ```
- **출력 예시**:
  ```text
  ========================================================================================
  GPU 1 [00000000:d8:00.0] - NVIDIA A100-PCIE-40GB (MIG Mode: Enabled)
  Temp: 42C | Power: 89W / 250W
  Memory: Used 0MB / Total 40960MB (Free: 40507MB)
  ----------------------------------------------------------------------------------------
    [MIG Instances]
    - Instance ID 1: MIG 3g.20gb (Profile ID 9)
    [mdev Devices]
    - UUID       : b3e78147-b667-41a0-bf3d-70444ae6cb2d
      Profile    : GRID A100-3-20C (Type: nvidia-476)
      sysfs Path : /sys/bus/mdev/devices/b3e78147-b667-41a0-bf3d-70444ae6cb2d
      Persistent : Yes (--auto)
  ========================================================================================
  ```

---

### (3) `gpu-manager create` (원스톱 자원 생성)
입력받은 프로필명을 파싱하여, MIG 모드 GPU인 경우 하드웨어 MIG 인스턴스(GI/CI)를 자동 생성한 후 vGPU mdev를 생성하고 `mdevctl --auto` 영구 자동 등록까지 한 번에 완료합니다.

- **구문**: `gpu-manager create --gpu <GPU_ID> --profile <PROFILE_NAME> [--count N] [--uuid UUID]`
- **예시 입력**:
  ```bash
  # GPU 1번 상에 GRID A100-3-20C vGPU 인스턴스 1개 원스톱 생성 (자동 영구 등록)
  gpu-manager create --gpu 1 --profile "GRID A100-3-20C"

  # 특정 커스텀 UUID를 지정하여 생성
  gpu-manager create --gpu 0 --profile "GRID A100-20C" --uuid "7e123456-7890-4abc-def1-234567890abc"
  ```

---

### (4) `gpu-manager delete` (자원 핀포인트 파괴)
특정 mdev UUID를 지정하여 지우거나, 지정된 GPU 상의 모든 자원을 삭제합니다. mdev 파괴 후 비어있는 잉여 하드웨어 MIG 인스턴스(Orphan GI)까지 핀포인트로 연동 삭제합니다.

- **구문**: `gpu-manager delete [--uuid <UUID> | --all --gpu <GPU_ID>]`
- **예시 입력**:
  ```bash
  # 특정 UUID mdev 핀포인트 삭제 및 1:1 매핑 하드웨어 GI 자동 파괴
  gpu-manager delete --uuid b3e78147-b667-41a0-bf3d-70444ae6cb2d

  # GPU 1번 상의 모든 mdev 및 하드웨어 MIG 인스턴스만 정밀 청소
  gpu-manager delete --all --gpu 1
  ```

---

### (5) `gpu-manager reset` (전면 자원 초기화)
시스템의 모든 GPU 또는 지정된 GPU에 존재하는 모든 mdev 디바이스 및 하드웨어 MIG 인스턴스를 일괄 파괴하여 깨끗한 초기 상태로 원복시킵니다.

- **구문**: `gpu-manager reset [--gpu <GPU_ID> | --all]`
- **예시 입력**:
  ```bash
  # GPU 1번의 모든 자원 전면 초기화
  gpu-manager reset --gpu 1

  # 호스트 전체(모든 GPU)의 자원 전면 초기화
  gpu-manager reset
  ```

---

### (6) `gpu-manager profiles` (가용 자원 조회)
각 GPU별 가용 메모리, GPU Slice 할당 상태, 프로필별 최대 수량 및 현재 생성 가능한 잔여 수량(`REMAINING CAPACITY`)을 표로 보여줍니다.

- **구문**: `gpu-manager profiles [--gpu <GPU_ID|all>]`
- **예시 입력**:
  ```bash
  gpu-manager profiles --gpu all
  ```

---

## 5. Dynamic Shell Autocomplete Setup Guide (Bash & Zsh)

`gpu-manager`는 터미널 `Tab` 키로 명령어, 옵션, 모드, 가용 프로필 및 실존 UUID를 동적으로 자동 완성합니다.

GPU index와 PCI BDF, 잔여 capacity가 있는 프로필, 생성 가능한 count, active/defined MDEV UUID, 실제 MIG GI ID는 `completion-values` 내부 조회 경로를 통해 실행 시점에 수집됩니다.

### ① 동적 자동 완성 (Dynamic Autocomplete) 특징
- **`gpu-manager create --gpu 1 --profile <TAB>`**: 현재 잔여 용량(`REMAINING CAPACITY > 0`)이 1개 이상 남아있는 생성 가능 프로필만 추천.
- **`gpu-manager delete --uuid <TAB>`**: 시스템에 현재 실제 정의되어 있는 mdev UUID만 추천.

### ② 셸 완성 스크립트 적용 방법

- **Bash 사용자**:
  ```bash
  # 현재 셸 세션에 즉시 적용
  eval "$(gpu-manager completion bash)"

  # 시스템 영구 적용 (추천)
  gpu-manager completion bash > /etc/bash_completion.d/gpu-manager
  ```

- **Zsh 사용자**:
  ```zsh
  # 현재 셸 세션에 즉시 적용
  eval "$(gpu-manager completion zsh)"
  ```

---

## 6. Cross-Verification with Native Linux Commands

`gpu-manager`에서 실행 및 보고되는 모든 자원은 리눅스 네이티브 명령어로 교차 검증할 수 있습니다.

```bash
# 1. GPU 모드 및 하드웨어 상태 검증
nvidia-smi -q -i 0000:d8:00.0 | grep -i "MIG Mode"

# 2. 하드웨어 MIG 인스턴스(GI/CI) 존재 여부 검증
nvidia-smi mig -lgi

# 3. mdevctl 영구 등록 및 활성 mdev 검증
mdevctl list --defined
mdevctl list

# 4. sysfs 디바이스 노드 바인딩 실제 검증
ls -l /sys/bus/mdev/devices/
```
