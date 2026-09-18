# GPU-manager 작업 TODO

기준일: 2026-09-04

## 결정된 방향

- `mold-agent`는 각 GPU 호스트에서 `gpu-manager` CLI를 subprocess로 호출한다.
- `gpu-manager`는 `stdout`으로 JSON만 반환하고 로그는 `stderr`로 출력한다.
- 종료 코드로 작업 성공/실패를 구분한다.
- 초기 통합은 CLI + JSON으로 진행하고, 장기 실행 작업이나 실시간 이벤트가 필요할 때만 socket/API 방식으로 확장한다.
- 실제 테스트 대상은 `gpu1`, `gpu2`, `gpu3`이다.
- 중앙 관리 plane은 `gpuccvm`의 `mold`, 호스트 연결 agent는 `mold-agent`이다.

## 우선순위 기준

- **P0**: 다른 VM의 GPU 리소스 삭제나 과다 할당을 막기 위한 차단 항목
- **P1**: 통합 전 반드시 해결해야 하는 CLI/JSON 계약과 오류 처리
- **P2**: 신뢰성, 호환성, 운영 편의성 개선
- **P3**: 기능 확장 및 장기 개선

## P0. 리소스 보호

- [x] 특정 `--gi-id` 삭제 시 대상 GI에 연결된 MDEV만 삭제하도록 수정
  - 대상: `mig_manager.py`, `mdev_manager.py`
  - `--all`일 때만 GPU 전체 리소스를 삭제
- [x] NVIDIA `vgpu -q` 기반 GI-MDEV 관계를 조회하고 결과에 반영
- [x] active MDEV 상태에 parent VF PCI BDF 저장
- [x] orphan GI를 단순 개수 비교로 삭제하지 않도록 수정
  - 관계가 불명확하면 자동 삭제하지 않고 경고 반환
- [x] MIG 조회 실패를 GI 없음으로 오인해 orphan cleanup하지 않도록 차단
- [x] MDEV와 hardware MIG의 중복/누락을 방지하도록 capacity 계산 재설계
  - GI에 매핑된 MDEV는 중복 차감하지 않고, 확인된 미매핑 MDEV는 추가 자원으로 계산
  - MIG/MDEV 상태 또는 매핑을 확인할 수 없으면 capacity와 destructive 작업을 차단
- [x] GPU별 배타적 lock 추가
  - mode 변경, create, delete, reset 작업을 같은 GPU 단위로 직렬화
- [x] 잘못된 모드 입력을 리소스 삭제보다 먼저 검증
- [x] destructive 작업에 대상 GPU, GI, MDEV 목록을 결과에 명시
- [x] `used_by_vm`이 있는 MDEV의 delete/reset/mode-change 연쇄 삭제 차단
- [x] VM 매핑 조회 실패를 `used_by_vm: None`과 구분해 리소스 삭제 차단
- [x] MDEV sysfs snapshot 불완전 상태를 실제 빈 목록과 구분해 destructive 작업 차단
- [x] sysfs parent가 없는 UUID도 VM 매핑을 확인한 뒤 삭제
- [x] sysfs parent가 없는 defined-only UUID도 defined parent 기반 GPU lock 후 삭제
- [x] targeted GI에서 free/unresolved MDEV는 보존하고, 확인된 free 대상 MDEV만 정리
- [x] orphan GI 정리에서 불완전한 MDEV snapshot을 빈 목록으로 오인하지 않도록 차단
- [x] `delete_all`에서 defined-state 선조회 실패 시 stop/undefine를 시작하지 않도록 보장
- [x] `delete_all --all`은 모든 대상 GPU를 사전검증한 뒤 destructive 명령을 시작
- [x] active 상태가 아닌 defined-only MDEV도 VM 매핑 확인 후 삭제
- [x] `delete_all`에서 MDEV stop/undefine 실패 시 해당 리소스를 보존하고 MIG 삭제를 건너뜀

완료 조건:

- 한 GI 삭제가 다른 GI 또는 다른 VM의 MDEV를 삭제하지 않는다.
- 상태 조회가 불완전할 때 orphan 리소스를 자동 삭제하지 않는다.
- 같은 GPU에 대한 동시 작업이 중복 생성이나 교차 삭제를 일으키지 않는다.

## P1. CLI 동작 계약

- [x] 모든 주요 handler가 결과를 반환하고 `main()`에서 종료 코드를 통합 처리
  - 오류 결과는 non-zero exit code
  - `doctor`는 검사 실행 성공과 `overall_health`를 분리
- [x] `stdout` JSON 모드에서는 JSON 외 텍스트를 출력하지 않도록 정리
- [x] `stderr`에만 debug/log/warning 출력
- [x] 공통 JSON 응답 스키마 확정
  - `schema_version`
  - `operation`
  - `request_id`
  - `status`
  - `result`
  - `error.code`, `error.message`, `error.retryable`
- [x] `create --count N`이 실제로 N개를 생성하도록 수정
- [x] 단일 `create`와 MIG one-stop 생성도 `remaining_capacity: 0`이면 외부 변경 전에 차단
- [x] `count >= 1` 및 capacity 초과 입력 검증
- [x] `create --persistent`와 `--non-persistent` 상호 배타 처리
- [x] `set`의 위치 인자와 `--mig/--vgpu/--passthrough` 충돌 거부
- [x] `delete`의 `--uuid`와 `--all` 충돌 거부
- [x] `mig destroy`에서 `--gi-id` 또는 `--all` 중 하나를 요구
- [x] `reset --all --gpu <ID>` 같은 모호한 조합 거부

완료 조건:

- 자동화 프로그램이 stdout JSON과 종료 코드만으로 성공/실패를 판단할 수 있다.
- 모순되거나 위험한 인자가 실행 전에 거부된다.
- 같은 schema version의 모든 명령 응답 구조가 예측 가능하다.

## P1. 외부 명령 및 상태 신뢰성

- [x] 호출하는 `nvidia-smi`, `mdevctl`, `systemctl`, `virsh` 명령의 return code를 모두 검증
  - `modprobe`는 직접 실행하지 않고 `lsmod`와 modules-load 설정을 점검하는 정책으로 유지
- [x] `mdevctl define` 성공 후 `start` 실패 시 define rollback
- [x] MIG 생성 후 MDEV 생성 실패 시 새로 생성된 hardware GI/MDEV만 rollback
- [x] 단일/전체 MDEV 삭제 단계별 실패 UUID와 명령 결과를 반환
- [x] MIG destroy의 CI 삭제 실패를 GI 삭제 성공으로 오인하지 않도록 차단
- [x] `mdevctl list --defined` 실패 시 MDEV/MIG destructive 작업 차단
- [x] `mdevctl list --defined` 실패를 정상적인 빈 정의 목록과 구분해 snapshot 신뢰도에 반영
- [x] MIG 자동 생성 후 VF/define/start 실패 시 새 GI rollback
- [x] `set_mig_mode()`에서 MIG 설정 후 실제 상태를 재조회
- [x] MIG 생성 후 실제 GI/CI ID를 재조회해 결과에 반영
- [x] `cmd_runner`에 기본 command timeout 추가
- [x] timeout, command-not-found, permission-denied를 구분된 오류 코드로 정의
- [x] sysfs 조회의 TOCTOU `OSError`를 항목 단위로 처리
- [x] 사용 가능한 VF가 없을 때 점유된 VF를 fallback으로 선택하지 않도록 수정
- [x] MDEV 생성 실패 시 새 GI의 CI/GI rollback 결과와 실패 상태를 상위 응답에 포함
- [x] MIG rollback에서 MDEV stop 실패 시 undefine를 진행하지 않고 active 리소스 보존
- [x] MDEV/MIG rollback과 orphan GI 정리에서 CI 삭제 성공 후에만 GI 삭제 수행
- [x] `delete_all`에서 MIG CI 삭제 실패 시 GI 삭제를 진행하지 않고 `partial_failure` 반환
- [x] `mig destroy --all`에서 MDEV stop 실패 시 GI 삭제를 진행하지 않고 실패 단계 반환
- [x] MIG `-dgi` 실패 시 대상 GI와 정리된 MDEV 범위를 포함한 오류 반환

완료 조건:

- 외부 명령 실패가 성공으로 위장되지 않는다.
- 중간 실패 후 정의된 MDEV나 MIG GI가 남지 않거나, 남은 리소스가 결과에 명시된다.
- 드라이버 hang이나 systemd 지연으로 CLI가 무기한 정지하지 않는다.

## P1. gpu1/gpu2/gpu3 호스트 검증

- [x] 각 호스트의 GPU 개수, 모델, PCI BDF, driver version 수집
- [x] 각 호스트의 CUDA/NVIDIA driver, `nvidia-smi` 상태 확인
- [x] `mdevctl` 설치 및 버전 확인
- [x] MIG 지원 및 현재 MIG mode 확인
- [x] SR-IOV VF 생성 상태 확인
- [x] `/sys/class/mdev_bus`와 profile별 `available_instances` 수집
- [x] VFIO module 및 vGPU daemon 상태 확인
- [x] 호스트별 동일 명령의 JSON schema와 exit code 비교
- [x] 실제 MDEV create -> status -> delete smoke test
- [x] `gpu1`에서 `used_by_vm: null` MDEV의 create -> status -> delete smoke test
- [x] `gpu3`에서 `used_by_vm: null` MDEV의 delete -> create -> get 복구 smoke test
- [x] `gpu3`에서 VM 사용 중 MDEV 삭제 시도 차단 및 리소스 유지 확인
- [x] gpu1에서 사용 중 GI targeted destroy의 불명확한 MDEV 매핑 차단 확인
- [x] 실제 MIG create -> status -> destroy smoke test
- [x] 실패 시나리오를 포함하므로 테스트용 빈 GPU와 rollback 절차를 먼저 확보
  - `gpu2` GPU1에서 free MDEV/GI 삭제, 빈 MIG 상태 생성/삭제, 기존 UUID/profile 복구 절차 검증

호스트 baseline: [`HOST_BASELINE_20260904_KO.md`](HOST_BASELINE_20260904_KO.md)

## P2. GPU 상태 및 capacity 정확성

- [x] `nvidia-smi` CSV를 Python `csv` 모듈로 파싱
- [x] `N/A` 및 빈 필드를 필드별로 안전하게 변환
- [x] 조회 실패와 실제 빈 목록을 구분
- [x] `get` 결과에 MDEV snapshot 불완전 상태와 destructive 차단 사유를 노출
- [x] MIG 활성 GPU의 `get` 결과에 확인된 MDEV-GI/vGPU VM 매핑 노출
- [x] 자동완성에서 sysfs와 snapshot이 확인되지 않은 정적 profile/count 후보 제거
- [x] sysfs type 정보가 없을 때 `mdevctl` 정의 type ID로 capacity 집계 보완
- [x] custom MDEV UUID를 생성 전 `uuid.UUID()`로 검증
- [x] PCI BDF 비교 시 domain/function 정책 확정 및 구현
  - VF와 물리 function의 function 번호는 다를 수 있어 function은 무시하되, PCI domain과 bus/slot은 반드시 일치시킨다.
- [x] 여러 VF의 profile capacity와 실제 VF 선택 로직 일치
  - VF별 `max_instance`를 GPU 전체 합산치로 보존하고, `available_instances` 합산값과 실제 빈 VF 탐색을 같은 profile 기준으로 사용
- [x] runtime sysfs의 `available_instances`를 capacity 상한에 반영
- [x] profile key 분리 필요성 검토
  - `gpu1`~`gpu3`의 동일 GPU VF에서 `type_id`, profile name, capacity 의미가 일치해 현재는 `(type_id)` 집계를 유지한다.
  - 다른 GPU 세대 또는 VF별 profile 차이가 확인되면 `(parent_vf, type_id)`로 승격한다.
- [x] GPU 모델을 확인하지 못할 때 무조건 A100 profile을 반환하지 않도록 수정
- [x] MIG 프로파일 파싱을 명시적 profile/GI parser로 교체하고 malformed 행을 unknown 처리
- [x] 상태 조회 snapshot을 만들고 capacity 계산에 동일 snapshot 사용
- [x] MIG 상태 조회 실패를 빈 GI 목록과 구분해 `get`/`profiles`/생성/삭제 경로에서 차단
- [x] MIG 활성 capacity에서 GI 매핑 MDEV 중복 차감 방지 및 확인된 미매핑 MDEV 자원 합산
- [x] free VF와 orphan GI가 있는 MIG GPU에서 기존 GI 재사용을 허용하고 불필요한 `-cgi` 실패를 방지

## P2. `doctor --fix` 안전성

- [x] root 권한과 실행 환경을 사전 확인
- [x] `--dry-run` 추가
- [x] 시스템 파일 변경 전 기존 파일 백업 또는 내용 비교
  - 동일 내용이면 재작성하지 않고, 변경 시 `.gpu-manager.bak` 백업을 먼저 생성한다.
- [x] `--yes` 또는 `--force`로 destructive 변경을 명시적으로 승인
- [x] `dnf`, `apt`, 기타 패키지 관리자 탐지
  - AbleStack은 `aspkg`를 `rpm` 호환 조회 backend로, `aspm`을 `dnf`/`yum` 호환 설치 backend로 사용한다.
- [x] `/usr/lib/nvidia/sriov-manage` 존재 여부 확인
- [x] 각 fix 단계의 성공/실패를 `actions_taken`에 정확히 기록
- [x] 하나라도 필수 단계가 실패하면 최종 결과를 `partial_failure` 또는 `error`로 반환

## P2. 테스트 기반 구축

- [x] 테스트 프레임워크 및 기본 실행 명령 정의
- [x] 외부 명령 mock fixture 작성
- [x] sysfs/mdev fixture 작성
- [x] `gpu_info` 단위 테스트
- [x] `capacity` 단위 테스트
- [x] `mdev_manager` create/delete/rollback 테스트
- [x] `mig_manager` mode/create/destroy 테스트
- [x] CLI parser와 exit code 테스트
- [x] `doctor --fix` 승인, root 권한, dry-run 테스트
- [x] JSON schema contract 테스트
- [x] timeout 및 권한 오류 테스트
- [x] GPU lock 획득, 재진입, timeout 테스트
- [x] 전체 GPU 작업의 다중 lock 획득 순서 테스트

## P3. 문서 및 운영 개선

- [x] README와 실제 JSON schema 동기화
- [x] `get`의 VFIO readiness 제공 여부를 문서와 구현 중 하나로 통일
  - `get`은 GPU/MDEV/MIG 상태를 제공하고, VFIO/IOMMU/service readiness는 `doctor`가 담당한다.
- [x] 미사용 MDEV의 `Used By VM : None` 출력 제거
- [x] `get` JSON에 MDEV별 `usage_state`와 GPU별 usage summary/readiness를 명시
- [x] Bash/Zsh completion을 실제 명령/옵션 목록과 일치시킴
- [x] Makefile이 Bash와 Zsh 설치 정책을 명확히 처리
- [x] 운영자용 rollback/runbook 작성 (`docs/OPERATIONS_RUNBOOK_KO.md`)
- [x] 호스트별 테스트 결과 수집 형식 정의 (`docs/HOST_TEST_RESULT_SCHEMA_KO.md`)
- [x] 지원 GPU, driver, vGPU manager 버전 매트릭스 작성 (`docs/SUPPORT_MATRIX_KO.md`)

## 완료된 항목

- [x] 런타임 GPU 후보 자동완성 추가
- [x] 잔여 capacity가 있는 프로필 자동완성 추가
- [x] `--count` 잔여 capacity 자동완성 추가
- [x] active/defined MDEV UUID 자동완성 연결
- [x] 실제 MIG GI ID 자동완성 연결
- [x] Bash/Zsh completion에서 공백 포함 프로필 후보 보존
- [x] AbleStack `aspkg`(rpm 호환 query) 및 `aspm`(dnf/yum 호환 install) 탐지 추가
- [x] `dnf`/`yum` fallback 및 `rpm` query-only 구분 추가
- [x] AbleStack 서버에서 `aspm`/`aspkg` 실제 설치 문법 검증
  - `gpu1`~`gpu3`에서 `aspkg -q mdevctl` 확인
  - `gpu1`에서 `aspm install --assumeno mdevctl` 성공
  - `gpu2`/`gpu3`은 초기 활성 repository 없음 확인
- [x] `gpu1`~`gpu3`에서 `baseos`와 `appstream` 활성화
  - 세 서버에서 `aspm config-manager --set-enabled baseos appstream` 성공
  - 세 서버에서 `aspm install --assumeno mdevctl` 재검증 성공

## 권장 실행 순서

1. P0 리소스 보호와 lock 설계
2. P1 CLI JSON/exit code 계약 확정
3. 외부 명령 오류 전파와 rollback 구현
4. mock 기반 단위/계약 테스트 구축
5. `gpu1`~`gpu3` 호스트 baseline 수집
6. 단일 호스트 smoke test
7. 다중 호스트 동시성, 재시도, 연결 단절 테스트
8. `doctor --fix`, completion, 문서 정리
9. 호스트별 로컬 CLI 검증 결과 정리

## 현재 상태

- [x] 프로젝트 정적 분석 완료
- [x] 테스트 토폴로지 확인: `gpu1`, `gpu2`, `gpu3`
- [x] 1단계 통합 방식 결정: CLI + JSON
- [x] Node/llhttp 실행 환경 복구
- [x] 코드 수정 시작
- [x] 테스트 환경 baseline 수집
- [x] `mold-agent`/`mold` 연동은 본 프로젝트 범위에서 제외

## 범위 제외. mold-agent/mold 통합

`gpu-manager`는 독립 실행 가능한 로컬 CLI로 운영하며, 중앙 관리 plane과 agent 간의 호출·상태 계약은 이 프로젝트에서 다루지 않는다.

- 연동 계약, subprocess 방식, agent timeout, 재시도, 상태 보고는 별도 프로젝트의 책임이다.
- `gpu-manager` 내부에서는 로컬 명령 timeout, JSON 결과, exit code, GPU lock만 보장한다.
  - queued, running, success, failed, timeout, cancelled, partial_failure
