# GPU-Manager

> **Unified CLI Toolkit for NVIDIA vGPU & MIG Management and Host Health Doctor**

`gpu-manager`는 Linux KVM/QEMU 하이퍼바이저 환경에서 NVIDIA A100 등 엔터프라이즈 GPU의 **MIG/vGPU/Passthrough 모드 전환**, **mdev(vGPU) 가상 장치 생명주기 관리**, **호스트 가상화 건강 진단 및 자동 복구(Doctor --fix)**, 그리고 **NVIDIA NLS 3.6.1 DLS 라이선싱 구축**을 단일 명령어 체계로 관리할 수 있는 통합 CLI 도구입니다.

---

## ✨ 주요 기능 (Key Features)

- ⚡ **단일 명령어 GPU 모드 전환 (`set`)**: `mig`, `vgpu`, `passthrough` 모드를 원클릭 전환
- 🛠️ **원스톱 vGPU 디바이스 관리 (`create` / `delete` / `reset`)**:
  - 남은 가용 용량(Remaining Capacity > 0) 프로필 동적 생성 (`create --profile`)
  - 특정 UUID 핀포인트 삭제 및 동적 Tap 완성 지원 (`delete --uuid`)
  - 특정 GPU 또는 시스템 전체 가상 자원 원클릭 초기화 (`reset`, `delete --all`)
- 📊 **통합 상태 및 사전에더점검 조회 (`get`)**: GPU 장치별 모드, 준비 상태, 생성된 mdev 목록 교차 검증
- 🏥 **호스트 가상화 헬스 닥터 (`doctor` / `check`)**:
  - IOMMU, GRID 드라이버, mdevctl, Persistence Daemon, VFIO 모듈 등 8가지 핵심 가상화 항목 진단
  - 자동 원클릭 자동 수리 엔진 지원 (`gpu-manager doctor --fix`)
- ⌨️ **Dynamic Shell Autocomplete 기본 탑재**: Bash 및 Zsh 동적 Tab 자동 완성 100% 지원
- 📚 **NVIDIA NLS 3.6.1 DLS 라이선싱 구축 매뉴얼 포함**: KVM UEFI 배포, OS 관리자 권한 설정(`enable_sudo.sh`), Portal 바인딩 가이드

---

## 🚀 빠른 시작 (Quick Start)

### 1. 설치 및 빌드 (Installation)

```bash
# 저장소 클론
git clone https://github.com/<YOUR_GITHUB_ID>/GPU-manager.git
cd GPU-manager

# 빌드 및 시스템 전체 설치 (/usr/local/bin/gpu-manager)
sudo make install
```

### 2. 호스트 가상화 상태 점검 및 자동 수리 (Doctor System)

```bash
# 호스트 8대 가상화 사전 점검
gpu-manager doctor

# 미설치 서비스(nvidia-sriov.service, persistence daemon 등) 자동 수리 및 설정
sudo gpu-manager doctor --fix
```

### 3. Shell Autocomplete 설정 (Bash / Zsh)

```bash
# Bash 동적 자동 완성 등록
echo 'eval "$(gpu-manager completion bash)"' >> ~/.bashrc
source ~/.bashrc

# Zsh 동적 자동 완성 등록
echo 'eval "$(gpu-manager completion zsh)"' >> ~/.zshrc
source ~/.zshrc
```

---

## 📖 주요 CLI 명령어 사용법 (Command Reference)

| 카테고리 | 명령어 | 설명 및 예시 |
| :--- | :--- | :--- |
| **모드 설정** | `gpu-manager set --gpu <N> <MODE>` | GPU 운영 모드 전환 (`mig`, `vgpu`, `passthrough`)<br>`gpu-manager set --gpu 1 vgpu` |
| **상태 조회** | `gpu-manager get [--gpu <N> \| --all]` | GPU 모드 및 vGPU mdev 상태 조회<br>`gpu-manager get --gpu 1` |
| **vGPU 생성** | `gpu-manager create --gpu <N> --profile <PROFILE>` | vGPU 디바이스 persistent 생성 및 `mdevctl --auto` 등록<br>`gpu-manager create --gpu 1 --profile "GRID A100-3-20C"` |
| **vGPU 삭제** | `gpu-manager delete --uuid <UUID>` | 특정 mdev 디바이스 핀포인트 삭제 및 cleanup<br>`gpu-manager delete --uuid 12345678-1234-...` |
| **전체 리셋** | `gpu-manager reset [--gpu <N>]` | 특정 GPU 또는 전체 mdev 디바이스 일괄 파괴 및 초기화 |
| **건강 진단** | `gpu-manager doctor [--fix]` | 호스트 가상화 8대 항목 점검 및 자동 복구 |

---

## 📚 상세 매뉴얼 문서 (Documentation)

- 📖 [GPU-Manager 사용자 종합 매뉴얼](file:///Users/ycyun/GolandProjects/GPU-manager/docs/GPU_MANAGER_MANUAL.md): 가상화 모드 전환 및 명령어 상세 가이드
- 🔑 [NVIDIA NLS 3.6.1 DLS 구축 가이드](file:///Users/ycyun/GolandProjects/GPU-manager/docs/DLS_LICENSING_GUIDE.md): DLS KVM 어플라이언스 설치, `/etc/adminscripts/enable_sudo.sh`, Portal 바인딩 및 Guest VM 라이선스 연동

---

## 📄 라이선스 (License)

본 프로젝트는 [MIT License](LICENSE)에 따라 자유롭게 이용, 수정 및 재배포할 수 있습니다.
