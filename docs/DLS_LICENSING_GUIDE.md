# NVIDIA DLS 3.6.1 (Delegated Licensing System) 공식 초기 구성 가이드

본 가이드는 [NVIDIA DLS 3.6.1 공식 User Guide](https://docs.nvidia.com/license-system/dls/3.6.1/nvidia-dls-user-guide/index.html) 표준 문서에 기반하여 작성된 **DLS 3.6.1 어플라이언스 초기 구축, OS 관리자 권한 설정, Portal 바인딩 및 게스트 라이선스 연동 매뉴얼**입니다.

---

## 1. DLS 3.6.1 사양 및 사전 준비 사항 (Prerequisites)

### ① 최소 시스템 자원 사양 (VM Sizing)
- **vCPU**: 최소 4 vCPUs
- **RAM**: 최소 8 GB
- **Disk**: 최소 15 GB (QCOW2 가상 디스크)
- **IP 설정**: 고정 IP 주소 (Static IP 또는 DHCP Reservation) 필수
- **시계 동기화**: NTP(Network Time Protocol) 동기화 필수

### ② 네트워크 방화벽 포트 요구사항 (Communication Ports)

| 포트 번호 | 프로토콜 | 방향 (Direction) | 용도 및 서비스 명칭 |
| :---: | :---: | :---: | :--- |
| **`443`** | TLS / TCP | Ingress / Egress | **vGPU 라이선스 획득/갱신(Lease/Renew)**, Web UI 및 REST API 접속 필수 |
| **`8081`** | TLS / TCP | Ingress | DLS 어플라이언스 관리자 웹 UI 초기 접속 포트 |
| **`80`** | HTTP / TCP | Ingress | Windows VM 종료 시 **라이선스 빠른 반납(Quick Release)** 포트 |
| **`8082`** | TLS / TCP | Bidirectional | HA (High Availability) 클러스터 노드 간 실시간 동기화 포트 |

### ③ 계정 구조 및 sudo 권한 활성화 (`/etc/adminscripts/enable_sudo.sh`)
- **OS 레벨 관리 계정 (SSH/Console)**:
  - `dls_admin`: 기본 어플라이언스 OS 관리 계정 (초기 비밀번호: **`welcome`**)
  - `rsu_admin`: 소프트웨어 업데이트 패칭 전용 sudo 계정 (초기 비밀번호: **`welcome`**)
- **OS 관리자 sudo 권한 활성화 스크립트**:
  - DLS 가상 어플라이언스는 보안 강화(Hardened Environment)가 적용되어 있어, OS 고정 IP 설정(`nmcli`), 보안 스캐닝 툴 설치, docker 직접 제어 등을 수행하려면 먼저 **`/etc/adminscripts/enable_sudo.sh`** 스크립트를 실행하여 sudo 권한을 승인해야 합니다.
  ```bash
  # sudo 권한 활성화 (어플라이언스 OS 콘솔 셸)
  sudo /etc/adminscripts/enable_sudo.sh
  ```
- **어플라이언스 애플리케이션 계정 (Web UI/API)**:
  - DLS 3.6.0+ RBAC(역할 기반 접근 제어) 지원: `DLS_ADMIN`, `DLS_OPERATOR`, `DLS_USER`
  - 최초 웹 UI 접속 시 사용자가 직접 관리자 계정(`dls_admin`) 암호를 입력하여 생성합니다.

---

## 2. [Step 1] DLS 가상 어플라이언스 배포 및 고정 IP / sudo 설정

### ① KVM 하이퍼바이저 VM 기동 (UEFI 적용)
```bash
# 1. 이전 미완료 생성 VM 정돈
virsh destroy nvidia-dls-server 2>/dev/null || true
virsh undefine nvidia-dls-server 2>/dev/null || true

# 2. bridge-MGMT 및 --boot uefi 적용 virt-install 기동
virt-install \
  --name nvidia-dls-server \
  --ram 8192 \
  --vcpus 4 \
  --disk /mnt/glue-gfs/nls-3.6.1-bios.qcow2,bus=virtio \
  --network bridge=bridge-MGMT \
  --boot uefi \
  --os-variant rhel8.0 \
  --import \
  --noautoconsole
```

### ② DLS VM OS 고정 IP(Static IP) 설정 명령어
DLS VM 콘솔(`virsh console nvidia-dls-server`) 접속 후 `dls_admin` (비밀번호: `welcome`)으로 로그인하여 실행합니다:

```bash
# 1. sudo 권한 활성화 실행
sudo /etc/adminscripts/enable_sudo.sh

# 2. 네트워크 인터페이스 이름 확인 (예: eth0 또는 enp1s0)
nmcli connection show

# 3. 고정 IP, 게이트웨이, DNS 지정 설정 (예시: 192.168.1.121/24)
sudo nmcli connection modify enp1s0 \
  ipv4.addresses 192.168.1.121/24 \
  ipv4.gateway 192.168.1.1 \
  ipv4.dns "8.8.8.8 1.1.1.1" \
  ipv4.method manual

# 4. 네트워크 연결 재시작 적용
sudo nmcli connection down enp1s0 && sudo nmcli connection up enp1s0

# 5. (대안) TUI 메뉴를 통한 IP 설정
sudo nmtui
```

---

## 3. [Step 2] DLS 웹 UI 최초 접속 및 초기 관리자 설정

1. **웹 브라우저 접속**:
   - `https://<DLS_SERVER_IP>:8081` 접속 (예: `https://192.168.1.121:8081`)
   - *안전하지 않은 사이트/인증서 경고 발생 시: [고급] ➔ [192.168.1.121(으)로 이동(안전하지 않음)] 선택*
2. **관리자 계정 생성 (New Admin User)**:
   - 계정명: `dls_admin`
   - 비밀번호: 사용자 지정 비밀번호 입력 후 등록 (Password 설정)
3. **DLS Instance Token 다운로드**:
   - 최초 로그인 후 Dashboard ➔ **Download DLS Instance Token** 클릭하여 최신 **`dls_instance_token_*.tok`** 파일 수령.

---

## 4. [Step 3] NVIDIA Portal 바인딩 & License Server File 다운로드

> [!IMPORTANT]
> **라이선스 매칭 중요 수칙**: `license_*.bin` 파일은 Portal에 업로드한 DLS Instance Token의 고유 식별자(JIT UUID)와 100% 일치해야 합니다. DLS 어플라이언스를 새로 설치하거나 DB를 재초기화한 경우 반드시 **새로 발급받은 Instance Token을 Portal에 올려서 새 `license_*.bin` 파일을 다운로드**해야 합니다. (그렇지 않을 경우 `Invalid license file for this service instance` 에러 발생)

1. **[NVIDIA Licensing Portal](https://nls.nvidia.com) 접속 로그인**
2. **Service Instances 등록**:
   - 메뉴 ➔ **Service Instances** ➔ **Create Service Instance**
   - **Upload DLS Instance Token**: Step 2에서 수령한 최신 **`dls_instance_token_*.tok`** 파일 업로드.
3. **vGPU 라이선스 할당 (License Entitlement Allocation)**:
   - 생성된 Service Instance 선택 ➔ **Entitlements** 탭 ➔ 사용하려는 vGPU / AI Enterprise 라이선스 수량 지정/할당.
4. **License Server File 다운로드**:
   - **Actions** ➔ **Download License Server File** 클릭하여 새로 발급된 **`license_*.bin`** 파일 수령.

---

## 5. [Step 4] DLS 서버 라이선스 충전 & Client Token 발급

1. **`license_*.bin` 파일 업로드 (라이선스 충전)**:
   - DLS 웹 UI (`https://<DLS_SERVER_IP>:8081`) 로그인
   - **Service Instance Management** ➔ **Actions** ➔ **Upload License Server File** 선택
   - Portal에서 받은 새 **`license_*.bin`** 파일 업로드 ➔ 라이선스 수량 활성화 확인.
2. **Client Configuration Token 발급**:
   - DLS 웹 UI ➔ **Client Configuration Tokens** 메뉴 ➔ **Create Client Configuration Token**
   - 생성된 **`client_configuration_token_*.tok`** 파일 다운로드.

---

## 6. [Step 5] Guest VM 클라이언트 토큰 적용 및 검증

### ① Linux Guest VM (RHEL / Rocky / Ubuntu)
```bash
# 1. 토큰 파일 지정 디렉터리로 배치
sudo mkdir -p /etc/nvidia/ClientConfigToken/
sudo cp client_configuration_token.tok /etc/nvidia/ClientConfigToken/
sudo chmod 744 /etc/nvidia/ClientConfigToken/client_configuration_token.tok

# 2. GRID 서비스 재시작
sudo systemctl restart nvidia-gridd

# 3. 라이선스 획득 검증 (License Status: Licensed 확인)
nvidia-smi -q | grep -i "License Status"
```

### ② Windows Guest VM
1. 탐색기로 `C:\Program Files\NVIDIA Corporation\vGPU Licensing\ClientConfigToken\` 폴더 생성
2. `client_configuration_token.tok` 복사
3. 서비스에서 `NVIDIA Display Container LS` 재시작 ➔ `nvidia-smi -q` 구동 후 `License Status: Licensed` 검증.
