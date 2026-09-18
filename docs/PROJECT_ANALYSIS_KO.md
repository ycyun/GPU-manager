# GPU-manager 프로젝트 분석

분석 기준: 2026-09-04

## 1. 프로젝트 개요

`gpu-manager`는 Linux KVM/QEMU 환경에서 NVIDIA GPU의 MIG, Standard vGPU, passthrough 모드와 MDEV 장치의 생명주기를 관리하는 Python CLI입니다. `doctor` 명령으로 IOMMU, NVIDIA vGPU 드라이버, mdevctl, VFIO 모듈, systemd 서비스 및 SR-IOV 설정을 점검하고 자동 수정할 수 있습니다.

주요 구성은 다음과 같습니다.

- `cli.py`: argparse 기반 CLI 진입점과 명령 라우팅
- `gpu_info.py`: GPU, MDEV, VM 점유, MIG 인스턴스 조회
- `capacity.py`: sysfs 기반 프로파일 및 잔여 용량 계산
- `mdev_manager.py`: MDEV 생성, 삭제, 전체 정리
- `mig_manager.py`: MIG 모드 전환과 MIG/MDEV 원스톱 생성
- `doctor.py`: 호스트 가상화 환경 점검 및 자동 수정
- `formatters/`: text, JSON, XML 출력

Python 문법 컴파일 검사와 표준 라이브러리 `unittest` 기반 테스트 116개가 통과했습니다. 테스트는 CLI 계약, JSON schema, capacity/snapshot, MDEV/MIG rollback 및 외부 명령 실패 전파를 포함합니다. `get` JSON과 텍스트 출력에는 MDEV별 `usage_state`와 GPU별 usage summary/readiness를 추가해 미사용 리소스 판정을 명시적으로 제공합니다.

## 2. 테스트 환경 토폴로지

실제 장비 검증 대상은 `gpu1`, `gpu2`, `gpu3` 서버입니다. 이 서버들은 `gpuccvm`의 `mold`가 관리하며, 각 호스트는 `mold-agent`를 통해 연결됩니다.

```text
gpuccvm
└── mold (CloudStack Management의 AbleCloud 포크/개량 버전)
    ├── mold-agent -> gpu1
    ├── mold-agent -> gpu2
    └── mold-agent -> gpu3
```

이 토폴로지에서는 다음 테스트 계층을 분리해야 합니다.

- **단위 테스트**: `gpu_info`, `capacity`, `mdev_manager`, `mig_manager`를 mock sysfs와 mock 외부 명령으로 검증
- **호스트 smoke test**: `gpu1`~`gpu3`에서 `nvidia-smi`, `mdevctl`, MIG, SR-IOV, VFIO 상태와 실제 장치 lifecycle 검증
- **로컬 CLI 호스트 smoke test**: `gpu1`~`gpu3`에서 실제 장치 lifecycle과 상태 수렴을 검증
- **로컬 동시성 테스트**: 동일 GPU lock, 다중 GPU 작업 순서, 부분 실패 및 상태 수렴을 검증

`mold`/`mold-agent`는 테스트 토폴로지의 외부 관리 계층으로만 기록하며, 연동 계약과 오케스트레이션 동작은 본 프로젝트의 범위에서 제외합니다.

## 3. 우선 수정이 필요한 문제

### P1. GPU 조회 실패 시 가짜 A100 데이터 반환

위치: `gpu-manager/modules/gpu_info.py:57`

`nvidia-smi`가 없거나 실행에 실패하면 실제 오류 대신 A100 GPU 2개를 반환합니다. 드라이버 장애나 잘못된 호스트에서 정상 상태로 오인할 수 있습니다.

권장 조치: 조회 실패를 명시적인 오류 상태로 반환하고, 테스트용 mock 데이터는 별도 테스트 경로로 분리합니다.

### P1. MIG 모드 변경 실패를 성공으로 반환

위치: `gpu-manager/modules/mig_manager.py:39`

`nvidia-smi -mig`와 GPU reset의 예외를 모두 무시한 뒤 항상 성공을 반환합니다. CLI 출력과 실제 GPU 상태가 달라질 수 있습니다.

권장 조치: 각 명령의 return code를 확인하고, 실패 원인을 반환하며, 변경 후 실제 MIG 상태를 재조회합니다.

### P1. MIG 생성 실패를 무시

위치: `gpu-manager/modules/mig_manager.py:113`

`nvidia-smi mig -cgi`가 실패해도 계속 MDEV 생성을 진행합니다. 하드웨어 MIG와 MDEV 상태가 서로 달라질 수 있습니다.

권장 조치: “이미 생성됨”인 경우만 허용하고 그 외 오류는 중단합니다.

### P1. CLI 오류 종료 코드가 0

위치: `gpu-manager/cli.py:451`

오류 메시지를 출력해도 `sys.exit(1)` 또는 예외 종료가 없어 자동화 도구가 실패를 감지하지 못합니다.

권장 조치: 모든 handler의 결과를 공통적으로 처리해 `status == error`이면 0이 아닌 종료 코드로 종료합니다.

### P1. MDEV 부분 실패와 삭제 실패 처리 부족

위치: `gpu-manager/modules/mdev_manager.py:67`, `gpu-manager/modules/mdev_manager.py:157`

`define` 후 `start`가 실패하면 persistent 정의가 남을 수 있습니다. 삭제 시 `stop`과 `undefine` 결과를 확인하지 않아 삭제되지 않은 장치를 성공으로 보고할 수 있습니다.

권장 조치: 실패 시 보상 cleanup을 실행하고, 단계별 결과와 실패 UUID를 반환합니다.

### P1. 잘못된 모드 입력이 리소스를 먼저 삭제

위치: `gpu-manager/modules/mig_manager.py:63`

`set_gpu_mode()`가 모드 유효성 검사 전에 MDEV와 MIG 인스턴스를 삭제합니다. 잘못된 모드 입력만으로 리소스가 파괴될 수 있습니다.

권장 조치: 모드 검증을 먼저 수행하고, 파괴 작업은 명시적 확인 또는 force 옵션을 요구합니다.

## 4. 중간 우선순위 문제

- GPU별 생성/삭제/모드 변경을 직렬화하는 lock이 없어 동시 실행 시 TOCTOU와 중복 생성이 발생할 수 있습니다.
- `find_sysfs_mdev_dir()`는 빈 VF가 없으면 점유된 VF를 fallback으로 반환합니다. `available_only=True`에서는 `None`을 반환해야 합니다. 위치: `gpu-manager/modules/gpu_info.py:130`
- sysfs 항목을 길이와 하이픈만으로 UUID로 판정합니다. `uuid.UUID()`와 디렉터리 검증이 필요합니다. 위치: `gpu-manager/modules/gpu_info.py:195`
- sysfs의 `available_instances`는 여러 VF에서 합산하고 실제 생성은 빈 VF를 순회해 선택하므로, VF별 `max_instance`도 합산해 profile capacity와 생성 가능량을 일치시켰습니다.
- sysfs 조회 실패 시 GPU 모델 확인 없이 A100 프로파일을 fallback으로 반환합니다. 위치: `gpu-manager/modules/capacity.py:92`
- MIG 출력은 profile, profile ID, GI ID를 명시적으로 추출하며 malformed instance 행은 빈 목록으로 숨기지 않고 snapshot unknown으로 표시합니다.
- 초기 분석에서 확인한 `mdevctl list --defined` 실패 시 빈 결과 오인은 수정했습니다. 현재는 정의 상태 조회에 `known` 플래그를 함께 반환하며, 실패 시 active MDEV snapshot도 불완전 상태로 표시해 destructive 작업이 차단됩니다.
- `doctor --fix`의 `dnf`, `systemctl`, `modprobe`, 파일 생성 실패가 최종 결과에 엄격하게 반영되지 않습니다. 위치: `gpu-manager/modules/doctor.py:149`
- `doctor --fix`는 root 확인, dry-run, 기존 systemd 파일 백업 없이 시스템 파일과 서비스를 변경합니다.
- `doctor --fix`가 `dnf`에 고정되어 Debian/Ubuntu 계열에서는 동작하지 않습니다.
- `mig destroy`는 `--gi-id`와 `--all`이 모두 없어도 성공할 수 있습니다.
- `set --mig --vgpu`처럼 상호 모순된 옵션을 argparse가 거부하지 않습니다.
- XML formatter는 숫자와 boolean을 모두 문자열로 변환해 JSON과 타입 계약이 다릅니다.

## 5. 문서와 구현 불일치

- 문서는 `get`이 VFIO readiness까지 보여준다고 설명하지만 실제 `get/status` 결과에는 해당 필드가 없습니다.
- 문서는 zsh 자동완성이 100% 지원된다고 설명하지만 생성 스크립트는 하위 명령과 옵션을 충분히 등록하지 않습니다.
- `get --all`은 기본 GPU 대상이 이미 `all`이라 별도 옵션으로서 의미가 거의 없습니다.
- README의 일부 로컬 문서 링크가 `file:///...` 절대 경로를 사용합니다.

## 6. 테스트 공백

최소한 다음 테스트가 필요합니다.

- `nvidia-smi`, `mdevctl`, `systemctl`, `modprobe` 성공/실패/미설치 시나리오
- MIG 모드와 MIG 인스턴스 생성 실패의 오류 전파
- MDEV define 성공 후 start 실패 시 cleanup
- 삭제 실패 시 error 결과 및 종료 코드
- 잘못된 모드 입력 시 기존 리소스가 삭제되지 않는지
- 여러 VF의 capacity 계산과 실제 VF 선택
- sysfs 항목이 조회 중 사라지는 경우
- 잘못된 MIG 출력과 빈 출력
- 권한 부족 및 root가 아닌 `doctor --fix`
- 동시 create/delete 실행

## 7. 권장 수정 순서

1. 외부 명령 실패 전파와 CLI 종료 코드 표준화
2. 잘못된 입력 검증을 리소스 삭제보다 먼저 수행
3. MIG/MDEV 부분 실패에 대한 보상 cleanup 추가
4. GPU별 배타적 lock 추가
5. 가짜 GPU와 무조건 A100 fallback 제거
6. sysfs/MIG 파싱 안정화
7. `doctor --fix`에 권한 확인, dry-run, 백업, 배포판별 패키지 처리 추가
8. 문서와 zsh 자동완성 구현 정합성 수정
9. 명령 실행을 mock하는 테스트와 실제 호스트 smoke test 추가

## 8. 분석 중 확인된 환경 문제

초기에는 Homebrew Node가 `libllhttp.9.3.dylib`를 요구하는 반면 활성 링크에는 `libllhttp.9.4.1.dylib`만 있어 `npm`과 `npx`가 실행되지 않았습니다. `llhttp`와 Node를 재설치하고 링크를 갱신한 뒤 문제가 해결되었습니다.

최종 확인 결과:

- Node: `v26.8.1`
- npm: `11.19.0`
- npx: `11.19.0`
- `brew linkage --test node`: 통과
- `npx skills add nvidia/skills --list`: 성공

이 문제는 프로젝트 코드가 아니라 Homebrew Node와 llhttp 동적 라이브러리 링크가 어긋난 환경 문제였습니다.

AbleStack 패키지 관리자 매핑은 다음과 같이 정의합니다. `aspkg`는 `rpm`과 같은 패키지 조회 backend이고, `aspm`은 `dnf`/`yum`과 같은 저장소 설치 backend입니다. 따라서 두 역할을 하나의 실행 파일로 가정하지 않고 query/install backend로 분리해야 합니다.

## 9. 추가 분석 결과

### P1. 특정 GI 삭제가 GPU 전체 MDEV를 삭제함

위치: `gpu-manager/modules/mig_manager.py:161`

`--gi-id`가 지정되어도 대상 GPU의 모든 active/defined MDEV를 먼저 수집하고 삭제합니다. 여러 VM이 서로 다른 MIG 인스턴스를 사용하는 환경에서는 다른 VM의 장치까지 삭제할 수 있습니다.

권장 조치: `--all`일 때만 전체 MDEV를 정리하고, 특정 GI 삭제 시 실제 GI-MDEV 관계를 확인해 대상 리소스만 삭제합니다.

### P1. orphan GI를 개수만으로 판정함

위치: `gpu-manager/modules/mdev_manager.py:119`

active MDEV 수와 hardware GI 수만 비교하고 각 장치의 실제 관계를 확인하지 않습니다. 조회가 일시적으로 불완전하면 정상 사용 중인 GI를 orphan으로 오인해 삭제할 수 있습니다.

권장 조치: GI 고유 ID와 MDEV parent 관계를 기준으로 매핑하고, 상태가 불확실하면 자동 삭제하지 않습니다.

### P1. MIG와 MDEV capacity를 잘못 결합할 수 있음

위치: `gpu-manager/modules/capacity.py:146`

MDEV slice 사용량과 hardware GI slice 사용량을 `max()`로만 결합합니다. 서로 다른 GI를 나타내는 경우 실제 사용량보다 작게 계산되어 과다 할당이 가능해질 수 있습니다.

권장 조치: 동일 GI는 한 번만 계산하고 서로 다른 GI는 합산하는 상태 모델로 변경합니다.

### P1. `create --count`가 일반 create에서 무시됨

위치: `gpu-manager/cli.py:168`

`create --count 3`을 입력해도 `MDEVManager.create_mdev()`를 한 번만 호출합니다. 문서와 CLI 옵션 계약이 실제 동작과 다릅니다.

권장 조치: count만큼 생성하고, 중간 실패 시 앞서 생성한 MDEV를 rollback하거나 부분 성공을 명확히 반환합니다.

### P1. MIG 생성 결과의 GI ID가 실제 하드웨어 ID가 아님

위치: `gpu-manager/modules/mig_manager.py:118`

결과에 `i + 1`을 사용하지만 NVIDIA가 할당한 실제 GI ID를 조회하지 않습니다. 반환 JSON과 실제 장치 상태가 달라질 수 있습니다.

생성 후 `nvidia-smi mig -lgi`와 `nvidia-smi mig -lci`를 재조회해 실제 GI/CI ID와 프로파일을 반환하도록 수정했습니다. CI 조회가 불가능한 경우 결과의 `compute_instance_id`는 `None`으로 남겨, 임의의 `0`을 실제 ID처럼 보고하지 않습니다.

### P2. `nvidia-smi`의 `N/A` 값 처리 부족

위치: `gpu-manager/modules/gpu_info.py:88`

전력 값만 `N/A`를 처리하고 메모리, 온도, index는 직접 숫자로 변환합니다. MIG 전환 중 드라이버가 일부 값을 제공하지 않으면 전체 조회가 실패할 수 있습니다.

권장 조치: Python `csv` 모듈과 필드별 안전 변환을 사용하고 누락 값은 `None` 또는 `partial_data`로 표시합니다.

### P2. 외부 명령에 timeout이 없음

위치: `gpu-manager/modules/cmd_runner.py:6`

`nvidia-smi`, `mdevctl`, `virsh`, `systemctl`이 멈추면 CLI도 무기한 대기할 수 있습니다.

권장 조치: 조회, 생성, 삭제, reset 명령에 서로 다른 기본 timeout을 적용하고 timeout을 명확한 오류로 반환합니다.

### P2. PCI 주소 비교에서 domain과 function을 무시함

위치: `gpu-manager/modules/gpu_info.py:21`

bus와 slot만 비교하므로 여러 PCI domain 또는 function을 사용하는 시스템에서 다른 GPU/VF를 잘못 연결할 수 있습니다.

권장 조치: 기본 비교는 전체 정규화 BDF를 사용하고, function 무시는 별도 명시적 함수로 분리합니다.

### P2. `count` 및 생성 전 capacity 검증 부족

위치: `gpu-manager/modules/mig_manager.py:82`, `gpu-manager/modules/mig_manager.py:113`

`count=0` 또는 음수도 성공으로 처리될 수 있으며, 생성 직전 capacity를 재검증하지 않습니다. 큰 count나 동시 실행에서 부분 생성이 발생할 수 있습니다.

권장 조치: `count >= 1` 검증, GPU lock 획득, 최신 capacity 확인, 실패 시 rollback을 적용합니다.

### P2. Doctor의 실행 성공과 호스트 건강 상태가 혼합됨

위치: `gpu-manager/modules/doctor.py:127`

호스트 상태가 `overall_health: FAIL`이어도 최상위 `status`는 `success`입니다. 검사 실행 성공과 호스트 건강 상태를 구분해야 합니다.

권장 조치: 두 필드의 의미를 명확히 정의하고 `overall_health`에 따라 CLI 종료 코드도 결정합니다.

## 10. 환경별 추가 테스트 목록

- 특정 GI 삭제 시 다른 GI의 MDEV가 유지되는지
- orphan 판정 시 GI-MDEV 매핑이 불완전하면 삭제를 보류하는지
- 실제 MIG GI ID와 반환 JSON이 일치하는지
- `create --count N`이 N개를 생성하고 부분 실패를 rollback하는지
- `count=0`, 음수 count, capacity 초과 입력이 거부되는지
- `nvidia-smi` CSV의 `N/A`와 비정상 출력 처리
- 외부 명령 timeout 및 timeout 종료 코드
- 다중 PCI domain/function 환경의 GPU 식별
- `gpu1`, `gpu2`, `gpu3` 각각의 GPU 수, PCI BDF, GPU 모델, 드라이버 버전 비교
- 세 서버의 MIG/vGPU/SR-IOV 지원 상태 차이 검증
- 한 호스트 작업 실패 시 다른 호스트 작업 결과와 전체 작업 상태의 일관성 검증

## 11. AbleStack 패키지 관리자 실측 결과

`gpu1`, `gpu2`, `gpu3`에서 패키지 설치 변경 없이 version/help/query 및 `--assumeno` dry-run을 수행했습니다.

| 호스트 | `aspm` | `aspkg -q mdevctl` | `aspm install --assumeno mdevctl` |
| :--- | :--- | :--- | :--- |
| `gpu1` | DNF 호환, `4.14.0` | `mdevctl-1.3.0-1.el9.x86_64` | 성공, 이미 설치됨 |
| `gpu2` | DNF 호환, `4.14.0` | `mdevctl-1.3.0-1.el9.x86_64` | 실패, 활성 repository 없음 |
| `gpu3` | DNF 호환, `4.14.0` | `mdevctl-1.3.0-1.el9.x86_64` | 실패, 활성 repository 없음 |

세 서버 모두 `/usr/bin/aspm`, `/usr/bin/aspkg`, `/usr/bin/dnf`, `/usr/bin/yum`, `/usr/bin/rpm`이 존재했습니다. 실측으로 `aspkg`는 RPM query 계열, `aspm`은 DNF install 계열이라는 매핑을 확인했습니다. 직접 실행한 `dnf`, `yum`, `rpm`은 AbleStack 정책으로 차단되었습니다.

결론적으로 `doctor`는 설치 backend로 `aspm`을 선택하고, 설치 여부 확인에는 `mdevctl` 실행 파일 또는 `aspkg -q`를 사용할 수 있습니다. 실제 설치가 필요한 경우에는 서버별 repository 정책을 먼저 확인해야 합니다.

추가로 세 서버에서 `aspm config-manager --set-enabled baseos appstream`을 실행해 두 repository를 활성화했습니다. 이후 세 서버 모두 `aspm repolist enabled`에서 `baseos`와 `appstream`이 확인되었고, `aspm install --assumeno mdevctl`도 성공했습니다. `mdevctl`은 이미 설치되어 있어 실제 설치 transaction은 수행되지 않았습니다.

## 12. 미사용 MDEV smoke test

`gpu1`의 GPU 0에서 `get --output json` 결과를 확인한 뒤 `used_by_vm: null`인 MDEV UUID만 테스트 대상으로 선택했습니다. `win11`에 연결된 두 UUID는 삭제 대상에서 제외했습니다.

- 기존 미사용 persistent MDEV 1개 삭제 성공
- 동일 profile로 non-persistent MDEV 생성 성공
- `get`에서 생성 UUID와 `used_by_vm: null` 확인
- 생성한 MDEV 삭제 성공
- 기존 UUID를 persistent 설정으로 재생성해 호스트 상태 복구
- 최종 조회에서 `win11` 연결 MDEV와 미사용 MDEV가 모두 유지됨

`gpu3`는 MDEV와 MIG가 없었지만 `/sys/class/mdev_bus` 하위 VF가 없었습니다. `/usr/lib/nvidia/sriov-manage -e all` 실행도 `No such device` 및 `Device or resource busy`로 실패해 create 테스트 대상에서 제외했습니다.

## 13. 사용 중 리소스 보호 및 timeout 실측

`gpu1` GPU 0에서 `used_by_vm: null`인 MDEV만 delete -> create -> status -> delete 대상으로 허용했습니다. `win11`에 연결된 MDEV 삭제는 보호 대상이며, 실제 조회에서 연결 UUID가 유지되는 것을 확인했습니다.

2026-09-04에 변경된 임시 코드로 `gpu1`, `gpu2`, `gpu3` 전체를 read-only `get --output json`으로 재검증했습니다. 세 호스트 모두 조회 성공했으며, gpu1/gpu2/gpu3의 VM 연결 MDEV는 각각 `win11`, `i-2-14-VM`/`i-2-4-VM`, `rocky10`으로 식별됐습니다. 각 호스트의 `used_by_vm: null` 항목은 별도로 표시됐고, MIG 활성 GPU의 GI/CI 조회도 성공했습니다. 이 전체 호스트 재검증 자체에서는 리소스 변경을 수행하지 않았습니다.

이후 gpu2 GPU 1에서 `used_by_vm: null`인 MDEV UUID `d61cfa5c-8f28-438f-b291-186c225cd121`만 선택해 실제 delete -> create -> get lifecycle을 수행했습니다. 삭제 후 동일 프로필 `GRID A100-2-10C`로 persistent MDEV를 재생성했고, 기존 GI `5`를 재사용했습니다. 새 UUID가 발급되었지만 MDEV 3개, GI `3/4/5`, profile, persistent 상태 및 `used_by_vm: null` 조건은 정상 복구되었습니다. VM 사용 중 MDEV에는 접근하지 않았습니다.

이후 gpu3 GPU 0에서 `used_by_vm: null`이고 매핑이 확인된 UUID `d61cfa5c-8f28-438f-b291-186c225cdf34`만 대상으로 실제 delete -> create -> get smoke test를 수행했습니다. 삭제와 동일 UUID의 persistent `GRID A100-10C` 재생성은 성공했고, 최종 조회에서 해당 UUID가 복구됐으며 `rocky10`에 연결된 다른 MDEV 2개는 그대로 유지됐습니다.

반대로 같은 gpu3 GPU 0의 `rocky10` 연결 UUID `d61cfa5c-8f28-438f-b291-186c225cdf32` 삭제를 시도했습니다. 명령은 `mdev_in_use`으로 거부됐고, 후속 조회에서도 해당 UUID와 연결 상태가 유지되어 사용 중 리소스 보호를 확인했습니다.

gpu1/gpu2에서 `nvidia-smi vgpu -q`를 read-only로 확인한 결과 active vGPU 블록에 MDEV UUID와 실제 GPU Instance ID가 함께 제공됐습니다. 이를 이용해 targeted GI destroy는 대상 GI에 매핑된 MDEV만 후보로 삼고, VM 사용 중이면 `mdev_in_use`, 매핑 누락/조회 실패면 `mdev_gi_mapping_unknown`으로 사전 차단합니다. 다른 GI의 MDEV는 삭제 대상에 포함하지 않습니다.

실제 gpu1에서 GI `3` targeted destroy를 시험했을 때, target MDEV 외에 GI 소유를 확인할 수 없는 free MDEV가 함께 존재해 `mdev_gi_mapping_unknown`으로 중단됐습니다. `nvidia-smi mig -lgi` 재조회에서 GI `3, 5, 6`이 모두 유지되어, 매핑 추정에 의한 오삭제가 없음을 확인했습니다. 이는 실패가 아니라 안전한 보류 결과입니다.

- `delete --uuid`는 `used_by_vm`이 있으면 `mdev_in_use` 오류로 차단
- `vm_mapping_known: false`인 MDEV도 사용 여부 불명확 상태로 보고 `mdev_in_use` 오류로 차단
- `delete --all`, `reset`, GPU mode 변경의 정리 단계도 사용 중 MDEV가 있으면 전체 작업을 차단
- 텍스트 `get` 출력에서는 미사용 MDEV의 `Used By VM : None` 줄을 생략
- 원격 사용 중 UUID 삭제 테스트는 `virsh` 상태 조회가 30초 이상 대기해 중단됐고, 대상 MDEV는 유지됨
- `cmd_runner`에 기본 30초 timeout과 return code `124` 처리를 추가해 무기한 대기를 방지

GPU별 작업에는 정규화된 PCI BDF 기반 file lock을 적용했습니다. `create`, `delete_all`, GPU mode 변경, MIG create/destroy가 동일 GPU에서 직렬화되며, `all` 작업은 BDF 정렬 순서로 모든 GPU lock을 획득합니다. 같은 프로세스 내부의 중첩 호출은 재진입 처리하고 lock timeout은 `gpu_lock_timeout`으로 반환합니다.

CLI handler는 결과를 반환하고 `main.py`가 이를 프로세스 종료 코드로 전달하도록 수정했습니다. 작업 성공은 exit `0`, 오류와 부분 실패는 exit `1`이며, `completion` 같은 생성 명령은 exit `0`을 유지합니다.

`nvidia-smi` GPU 조회는 표준 CSV parser와 필드별 변환을 사용하도록 수정했습니다. quoted model명과 공백을 보존하고 `N/A`/빈 숫자는 `None`으로 반환하며, 명령 실패 시 임의의 A100 목록을 생성하지 않습니다.

상위 조회 API를 추가해 `success`, `empty(no_gpu_detected)`, `error(gpu_query_failed/gpu_query_unavailable)`를 구분했습니다. `get`과 `profiles`는 이 결과를 그대로 반환하며, 자동화 호출자는 목록이 비어 있다는 이유만으로 하드웨어가 없다고 단정하지 않을 수 있습니다.

단일 MDEV 삭제는 `mdevctl stop`과 `undefine`의 return code를 각각 확인합니다. 어느 단계라도 실패하면 `mdev_stop_failed` 또는 `mdev_undefine_failed`와 실패 UUID를 반환하고, 후속 MIG orphan cleanup은 실행하지 않습니다.

전체 MDEV 삭제도 각 UUID의 stop/undefine 결과를 수집하며, 하나라도 실패하면 `partial_failure`와 `failures` 목록을 반환합니다. 따라서 `set`의 선행 정리가 부분 실패한 경우 모드 변경을 계속하지 않고 실패 결과를 상위 CLI에 전달합니다.

`delete_all`은 active MDEV 삭제 전에 `mdevctl list --defined`를 먼저 성공시켜야 합니다. 정의 상태 조회가 실패하면 stop/undefine를 호출하지 않고 `mdev_state_unknown`으로 중단하며, active 목록에 없는 defined-only MDEV도 VM 매핑을 확인한 뒤에만 정리합니다.

단일 MDEV 삭제 후 orphan GI 정리도 active MDEV snapshot completeness를 먼저 확인합니다. sysfs 조회가 불완전하면 MDEV 0개로 해석하지 않고 `skipped`로 종료해 다른 GI 삭제를 시도하지 않습니다.

`delete_all`의 MIG cleanup도 `-dci` 반환코드를 먼저 검증합니다. CI 삭제가 실패하면 `-dgi`를 호출하지 않고 `partial_failure`의 `failures`에 GPU와 반환코드를 기록해, hardware MIG를 불완전하게 삭제하는 후속 동작을 차단합니다.

`mig destroy --all`도 각 MDEV의 stop을 undefine보다 먼저 확인합니다. stop 실패 시 undefine 및 MIG GI 삭제를 계속하지 않고 `mdev_stop_failed`와 실패 UUID/단계를 반환해 active 상태가 불명확한 리소스를 보존합니다.

MIG `-dgi` 단계가 실패하면 `mig_gpu_destroy_failed`와 대상 GI 목록, 이미 정리된 MDEV UUID, 반환코드를 함께 반환합니다. 따라서 하드웨어 GI 삭제 실패가 단순 일반 오류 메시지로 축약되지 않습니다.

`doctor --fix --yes`의 각 서비스 명령, 모듈 로드, systemd reload 및 설정 파일 기록은 `actions_taken`에 action/status/return code를 남깁니다. 하나라도 실패하면 최종 결과를 `partial_failure`로 반환하며, `--dry-run`은 외부 명령과 파일 변경을 실행하지 않습니다.

doctor가 관리하는 persistence fallback, VFIO module 설정, SR-IOV service 파일은 기존 내용과 비교해 동일하면 재작성하지 않습니다. 내용이 다르면 기존 파일을 `.gpu-manager.bak`으로 먼저 보존하고, 백업에 실패하면 원본을 덮어쓰지 않습니다.

외부 명령 실행기는 `command not found`를 exit `127`, `permission denied`를 exit `126`, timeout을 exit `124`로 구분합니다. `check=True` 호출도 동일한 return code를 `CalledProcessError`로 전달하므로 상위 작업이 실패 원인을 잃지 않습니다.

custom MDEV UUID는 `mdevctl define` 실행 전에 표준 UUID 형식으로 검증합니다. 잘못된 UUID는 `invalid_uuid` 오류로 반환되며 외부 명령을 실행하지 않습니다.

`create --count N`은 실제 sysfs 프로파일과 활성 MDEV 상태에서 계산한 잔여 capacity를 먼저 확인합니다. 잔여 수량보다 큰 요청은 `capacity_exceeded`로 외부 생성 명령 없이 거부합니다. GPU 또는 sysfs 프로파일 조회가 불가능한 경우에는 사전 검증을 건너뛰고 기존 생성 단계가 구체적인 환경 오류를 반환하도록 해, 정적 fallback 정보로 실제 호스트 상태를 잘못 차단하지 않습니다.

단일 MDEV 생성과 MIG one-stop 생성도 동일한 사전 capacity 경로를 사용합니다. 실제 `gpu2` GPU1에서 profile 잔여량이 0인 상태의 두 생성 요청이 모두 `capacity_exceeded`, exit `1`로 종료됐고 hardware/MDEV 변경은 실행되지 않았습니다.

Destructive 결과에는 `target_gpus`, `target_mdev_uuids`, `target_gi_ids`를 포함해 작업 전 대상 범위를 남깁니다. 단일 MDEV 삭제 결과에도 대상 GPU를 포함합니다.

UUID로 지정하는 단일 MDEV 삭제도 parent VF PCI BDF를 먼저 확인한 뒤 동일 GPU lock을 획득합니다. 따라서 `create`, `delete`, `delete --all`, `reset`, mode 변경이 같은 GPU에서 동시에 실행될 때 단일 삭제만 lock을 우회하는 경로를 제거했습니다.

sysfs에서 일시적으로 사라진 defined-only MDEV도 `mdevctl list --defined`의 parent PCI를 사용해 동일한 물리 GPU lock을 획득합니다. defined snapshot이 실패하거나 active/defined 어느 쪽에서도 UUID를 확인할 수 없으면 삭제를 실행하지 않습니다.

orphan cleanup은 MDEV가 없더라도 먼저 `nvidia-smi mig -lgi` 조회 성공 여부를 확인합니다. 조회 실패를 GI 없음으로 해석하지 않고 `skipped`로 반환해, 상태 불명확 시 hardware MIG를 삭제하지 않습니다.

MDEV 생성 실패 롤백과 orphan GI 정리에서도 `-dci` 성공을 확인한 뒤에만 `-dgi`를 실행합니다. CI 삭제가 실패하면 GI는 보존하고 `failed_stage: destroy_compute_instance`와 반환코드를 결과에 남겨, 활성 compute instance가 남은 GI를 후속 단계에서 삭제하지 않도록 차단합니다.

MIG destroy는 `-dci`와 `-dgi`를 각각 검증합니다. CI 삭제가 실패하면 GI 삭제를 계속하지 않고 `mig_compute_destroy_failed`를 반환합니다.

MIG 상태 snapshot은 GI 목록뿐 아니라 CI(`-lci`) 조회 성공 여부도 함께 검증합니다. GI가 조회되더라도 CI 조회가 실패하면 `mig_state_known: false`로 반환해 capacity 계산과 destructive 작업을 차단합니다.

`mdevctl list --defined`가 실패하면 정의된 MDEV 목록이 불완전한 것으로 간주합니다. `delete_all`과 `mig destroy --all`은 이 경우 hardware MIG 삭제를 진행하지 않고 `mdev_state_unknown`으로 중단합니다.

MIG 활성 상태에서 단일 MDEV 생성이 새 GI를 만들었지만 이후 사용 가능한 VF가 없거나 define/start가 실패하면, 작업 전후 GI 차집합으로 추적한 새 GI만 rollback합니다. 기존 GI는 rollback 대상에 포함하지 않습니다.

MDEV 생성 실패 시 CI 제거와 GI 제거의 반환코드를 각각 보존합니다. MDEV start 실패 후 새 GI rollback까지 실패하면 최종 상태를 `partial_failure`로 올리고, GI별 실패 단계와 반환코드를 JSON에 포함해 운영자가 남은 리소스를 확인할 수 있도록 합니다.

MIG 원스톱 rollback에서 MDEV stop이 실패하면 undefine를 호출하지 않습니다. active 상태가 불명확한 MDEV를 보존하고 `failed_stage: stop`과 반환코드를 기록해 후속 운영 조치를 가능하게 합니다.

`gpu2` GPU1에서 `used_by_vm: null`인 MDEV를 실제로 delete한 뒤 동일 UUID와 `nvidia-475` profile로 재생성했습니다. 기존 GI 3/4/5는 보존되었고 재생성 결과에 `reused_mig_instance: true`, `created_gi_ids: []`가 기록되었으며, 최종 `get`에서 MDEV 3개와 GI 3개가 모두 복구되었습니다.

같은 GPU에서 MIG one-stop `mig create --profile "GRID A100-2-10C" --count 1`도 별도 GI 생성 없이 성공했습니다. 임시 MDEV는 검증 후 삭제하고 원래 UUID를 다시 생성했으며, 최종 상태의 GI 3/4/5와 MDEV 3개, `used_by_vm: null` 상태를 재확인했습니다.

MDEV 생성용 VF 탐색은 점유 중인 VF를 fallback으로 선택하지 않습니다. 해당 GPU에 사용 가능한 VF가 없으면 create가 명확한 SR-IOV/VF 오류를 반환하고, 기존 MDEV parent를 재사용하지 않습니다.

PCI 식별은 VF와 물리 function의 function 번호 차이는 허용하지만 PCI domain과 bus/slot은 모두 일치해야 하는 정책으로 통일했습니다. 따라서 서로 다른 PCI domain에 같은 bus/slot이 존재하는 환경에서 VF를 다른 GPU의 자원으로 잘못 귀속하지 않습니다.

capacity 계산은 runtime sysfs profile과 active MDEV/MIG snapshot을 호출자에게서 전달받을 수 있습니다. `get`, 자동완성, 생성 사전검증에서 같은 조회 결과를 재사용해 한 번의 판단 중 sysfs나 MIG 상태가 바뀌는 TOCTOU 가능성을 줄였고, profile 조회가 실패하면 정적 profile로 대체하지 않습니다.

MIG GPU에서 MDEV를 삭제한 뒤 orphan GI가 남을 수 있는 환경을 고려해, 동일 profile의 GI 수가 active MDEV 수보다 많고 runtime sysfs free slot이 있을 때는 기존 GI를 재사용합니다. 이 경우 새 `-cgi`를 호출하지 않고 MDEV define/start로 복구하며, 결과에 `reused_gi_ids`를 기록합니다. 조건이 충족되지 않으면 기존 hardware GI 생성 검증을 유지합니다.

sysfs snapshot은 base/VF/MDEV type 파일을 각각 독립적으로 읽습니다. 조회 중 VF가 사라지거나 type 파일 접근이 실패해도 해당 항목만 건너뛰거나 `unknown`으로 남기고 전체 `get`을 중단하지 않습니다.

동시에 snapshot completeness도 반환합니다. 따라서 조회 중 VF가 사라진 경우 빈 MDEV 목록을 안전한 상태로 간주하지 않고 `mdev_state_unknown`으로 delete/reset/mode-change를 차단합니다.

UUID 삭제 대상의 sysfs parent가 사라진 경우에도 VM 매핑을 별도로 확인합니다. 매핑된 VM이 있으면 `mdev_in_use`, 매핑을 확인할 수 없으면 `mdev_state_unknown`으로 차단해 parent 부재를 미사용으로 오인하지 않습니다.

`get`과 `profiles` handler도 이 completeness를 버리지 않습니다. JSON 결과의 GPU별 `mdev_state_known`, `mig_state_known`, `mdev_gi_mapping_known`과 `warnings`로 상태 불완전 및 destructive 차단 사유를 표시하고, 불완전한 `profiles`에서는 capacity를 계산하지 않습니다. MIG 비활성 GPU의 `No MIG-enabled devices found`는 정상적인 빈 상태로 처리합니다.

여러 VF에 같은 profile이 제공되는 호스트에서는 `available_instances`뿐 아니라 profile 설명의 VF별 `max_instance`도 합산합니다. 생성은 실제로 `available_only=True`인 빈 VF를 선택하므로, GPU 전체 capacity와 생성 경로가 같은 runtime 자원 범위를 사용합니다.

MIG 활성 GPU의 capacity는 hardware GI와 vGPU MDEV의 관계를 확인한 후 계산합니다. GI에 매핑된 MDEV는 GI 예약분에 중복 차감하지 않고, 매핑이 확인된 미매핑 MDEV는 별도 slice/메모리 점유로 합산합니다. MIG 또는 MDEV-GI 매핑 조회가 실패하면 profile/count 자동완성과 capacity를 반환하지 않습니다.

MIG 활성 GPU의 `get` 결과에는 NVIDIA vGPU 조회로 확인된 MDEV별 `gpu_instance_id`와 `vgpu_vm_name`도 포함합니다. 매핑되지 않은 MDEV는 임의의 GI를 지정하지 않고 기존 상태만 반환합니다.

targeted GI 삭제는 `used_by_vm`이 있거나 VM 매핑이 불명확한 MDEV가 있으면 계속 차단합니다. 반대로 매핑이 확인된 대상 GI의 free MDEV만 삭제하고, 매핑되지 않았지만 free인 MDEV는 건드리지 않은 채 대상 GI 삭제를 진행할 수 있도록 해, 사용 중인 리소스 보호와 운영 가능한 free 리소스 정리를 함께 만족합니다.

일부 NVIDIA 환경에서는 활성 MDEV의 sysfs `mdev_type` 링크가 일시적으로 없지만 `mdevctl list --defined`에는 type ID가 남아 있습니다. 이 경우 정의 정보의 parent/type을 fallback으로 사용해 `type_id`와 capacity 집계가 `unknown`으로 누락되지 않도록 했습니다.

profile name도 동일 VF의 `mdev_supported_types/<type_id>/name`에서 보완합니다. 따라서 sysfs 링크가 일시적으로 끊긴 경우에도 `get`에서 `unknown` 대신 확인 가능한 `GRID A100-*` 프로파일을 표시할 수 있습니다.

profile/count 자동완성은 정적 capacity fallback을 사용하지 않습니다. 실제 sysfs 지원 프로파일과 완전한 MDEV snapshot이 확인될 때만 잔여 후보를 제안해, 생성할 수 없는 profile이 자동완성에 나타나는 문제를 방지합니다.

active MDEV 상태에는 `parent_pci`를 추가해 MDEV가 연결된 SR-IOV VF를 보존합니다. 다만 NVIDIA MIG GI와 VF의 직접 소유 관계는 현재 드라이버 출력만으로 확정할 수 없어, 해당 매핑이 확보되기 전까지 targeted orphan 삭제는 계속 보류합니다. MIG 원스톱 생성은 작업 전후 GI ID 차집합을 기준으로 새 GI만 추적하고, 이후 MDEV 생성이 실패하면 추적된 MDEV/GI만 rollback합니다.

실제 lifecycle smoke test는 `gpu2` GPU1에서 수행했습니다. 사전 `get`에서 MIG GI 3/4/5와 MDEV 3개가 모두 `used_by_vm: null`이고 `vgpu_mapping_known: true`임을 확인한 뒤, free 리소스만 `mig destroy --all`로 제거했습니다. 이어 raw MIG `2g.10gb` 1개 생성 후 `get`에서 GI 5/CI 0을 확인했고, 다시 제거한 다음 동일 profile의 persistent MDEV 3개를 재생성했습니다. 최종 상태에서 GI 3/4/5, MDEV 3개, VM 미사용 상태가 복구됐으며 MDEV UUID는 새로 발급됐습니다.
