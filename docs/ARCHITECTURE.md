# NVIDIA A100 KVM 가상화 시스템 아키텍처 명세서 (ARCHITECTURE.md)

본 문서는 Rocky 9.7 KVM 환경에서 NVIDIA A100-PCIE-40GB GPU를 가상머신(VM)에 할당하고 관리하기 위한 **4가지 핵심 가상화 아키텍처**와 **`gpu-manager` / `vm-manager` 디커플링 시스템 구조**를 정의합니다.

---

## 1. 4가지 GPU 가상화 유즈케이스 명세

```
                               ┌───────────────────────────────────────────────┐
                               │            NVIDIA A100-PCIE-40GB              │
                               └───────────────────────┬───────────────────────┘
                                                       │
        ┌──────────────────────┬───────────────────────┴───────────────────────┬──────────────────────┐
        ▼                      ▼                                               ▼                      ▼
  [Case 1]               [Case 2]                                        [Case 3]               [Case 4]
  Direct Passthrough     Passthrough + Guest MIG                         Host vGPU              Host MIG + mdev
  ──────────────────     ───────────────────────                         ─────────              ───────────────
  - GPU 전체 할당        - GPU 전체 Passthrough 후                       - Host vGPU Manager    - Host에서 MIG 생성
  - VFIO-PCI 직접 바인딩  - Guest 내부에서 MIG 켜기                      - mdevctl 영구 등록    - mdevctl 영구 등록
  - 100% 베어메탈 성능    - Guest VM 안의 K8s GPU 분할에 활용             - Time-Slicing 분할    - 하드웨어 SM/Mem 완전격리
  - 라이선스 선택적      - 라이선스 선택적                               - vGPU 라이선스 필수   - vGPU 라이선스 필수
```

### (1) Case 1: Direct PCIe Passthrough
- **개념**: 물리 GPU 1개 이상을 가상머신에 1:1로 직접 할당 (VFIO-PCI).
- **특징**: 베어메탈 대비 99% 이상 성능, 하드웨어 분할 없음, 라이선스 불필요.
- **적용**: 대규모 LLM 모델 파인튜닝 / 초대형 인퍼런스 작업.

### (2) Case 2: Direct Passthrough + In-Guest MIG
- **개념**: GPU 전체를 VM에 Passthrough 할당한 뒤, VM 내부 OS에서 `nvidia-smi -mig 1`을 활성화.
- **특징**: VM 내부에서 Kubernetes `nvidia-device-plugin`을 연동하여 Pod 단위 GPU 분할.
- **적용**: 단일 가상머신 기반 멀티테넌트 컨테이너 클러스터.

### (3) Case 3: Host Standard vGPU (vGPU Manager + mdevctl)
- **개념**: 호스트에서 MIG를 끈 상태에서 NVIDIA vGPU Manager를 통해 mdev(Mediated Device) 생성.
- **특징**: Time-slicing 기반 메모리/SM 분할, `mdevctl --auto`를 통한 호스트 재부팅 영구 보존.
- **라이선스**: NVIDIA vGPU (vCS/GRID) 라이선스 필수.

### (4) Case 4: Host MIG + vGPU mdev (One-Stop MIG)
- **개념**: 호스트에서 MIG 인스턴스(GI/CI)를 생성한 후, 해당 하드웨어 격리 인스턴스 위에 vGPU mdev 생성.
- **특징**: SM/캐시/메모리 완전 하드웨어 격리 + `mdevctl --auto` 영구 보존.
- **라이선스**: NVIDIA vGPU (vCS/GRID) 라이선스 필수.

---

## 2. 2대 독립 프로그램 구조 (`gpu-manager` vs `vm-manager`)

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                            /mnt/glue-gfs/tools/                             │
└──────────────────────────────────────┬──────────────────────────────────────┘
                                       │
       ┌───────────────────────────────┴───────────────────────────────┐
       ▼                                                               ▼
[1. gpu-manager] (GPU 매니저)                                    [2. vm-manager] (VM 매니저)
─────────────────────────────                                    ───────────────────────────
- 호스트 물리 GPU & sysfs 디바이스 제어                           - QCOW2 이미지 / storage 관리
- MIG On/Off & 원스톱 mdev 생성                                   - Jinja2 XML 템플릿 렌더링 (Rocky9, Ubuntu24, Win11)
- mdevctl 영구 등록 (--auto) 관리                                 - virsh CLI / libvirt SDK 통합 제어
- 다중 출력 포맷터 (text, json, xml)                             - VM 생성/삭제 및 GPU(PCIe/mdev) Attach/Detach
- 프로필별 Remaining Capacity 계산                               - DLS 라이선스 토큰 자동 배치
```

---

## 3. mdevctl 영구 보존 (Persistence) 메커니즘

Rocky Linux 9.7 호스트 환경에서 KVM 재부팅 시에도 생성된 vGPU/MIG mdev 장치가 사라지지 않도록 `mdevctl` 시스템과 연동합니다.

1. **생성 메커니즘**:
   ```bash
   mdevctl define -u <UUID> -d <PCI_BUS_ID> -t <MDEV_TYPE_ID> --auto
   mdevctl start -u <UUID>
   ```
2. **저장 위치**: `/etc/mdevctl.d/<UUID>` 및 `/etc/mdevctl.d/auto/<UUID>`
3. **복구 메커니즘**: 호스트 부팅 시 `systemctl enable mdevctl`에 의해 영구 등록된 mdev 장치 자동 기동.
