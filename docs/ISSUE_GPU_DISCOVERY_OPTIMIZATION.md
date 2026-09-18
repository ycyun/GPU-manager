# [Bug Fix & Enhancement] Optimize gpudiscovery.sh with direct sysfs queries and robust mdev detection

## Issue Title
`[KVM] Optimize gpudiscovery.sh by querying sysfs directly and improving mdev/vGPU discovery`

---

## 1. Summary / 개요
`gpudiscovery.sh` 스크립트에서 GPU 노드의 하드웨어 정보(IOMMU Group, SR-IOV VF Counts, NUMA Node) 수집 시 `virsh nodedev-dumpxml` 및 XML 파싱 오버헤드를 줄이고 `sysfs` 직접 조회 방식으로 변경하여 성능과 안정성을 향상시켰습니다. 또한 다양한 KVM 및 NVIDIA vGPU 환경에서 활성 mdev 인스턴스가 누락되지 않도록 사전 캐시 및 다중 탐색(Option A/B/C) 로직을 개선하였습니다.

---

## 2. Problem Statement / 문제점
1. **과도한 virsh/xmlstarlet 의존성 및 오버헤드**:
   - 기존 구현에서는 GPU의 IOMMU Group, SR-IOV VF 개수, NUMA Node를 조회할 때마다 `virsh nodedev-dumpxml`을 호출하고 `xmlstarlet`으로 XML을 파싱하여 호스트에 다수의 GPU가 존재할 때 불필요한 지연이 발생합니다.
2. **vGPU (MDEV) 인스턴스 탐색 누락 가능성**:
   - 기존 방식은 `$PROF_DIR/devices/*` 디렉토리 경로만 단일 조회하므로, 커널/드라이버 버전에 따라 `$PROF_DIR/<UUID>` 또는 글로벌 mdev 경로에만 노출되는 활성 vGPU 인스턴스를 탐색하지 못하는 한계가 있었습니다.
3. **SR-IOV VF 활성화 여부 판별 한계**:
   - `sriov_totalvfs`가 0으로 표기되는 특정 드라이버/하이퍼바이저 구성에서 실제 `virtfn0` 링크가 존재함에도 VF 인스턴스 조회를 건너뛰는 현상이 있었습니다.

---

## 3. Proposed Changes / 개선 내용

1. **`sysfs` 직접 조회를 통한 성능 및 안정성 최적화**:
   - `get_iommu_group`: `/sys/bus/pci/devices/<BDF>/iommu_group` 링크 직접 읽기
   - `get_sriov_counts`: `sriov_totalvfs` 및 `sriov_numvfs` 파일 직접 읽기
   - `get_numa_node`: `numa_node` 파일 직접 읽기
2. **mdev 전역 캐시 및 다중 탐색 지원 (`build_mdev_cache` & `process_mdev_instances`)**:
   - `/sys/bus/mdev/devices/*`를 스캔하여 전역 연관배열(`global_mdev_parent`, `global_mdev_type`)에 사전 캐싱
   - 3가지 탐색 경로(Option A: devices/, Option B: UUID 폴더, Option C: 전역 캐시 역방향 매칭)를 순차 검사하고 `seen_uuids`를 통해 중복 방지
3. **SR-IOV VF 탐색 조건 완화**:
   - `TOTALVFS > 0` 외에 `virtfn0` 심볼릭 링크 존재 여부를 조건에 추가하여 VF 탐색 누락 방지

---

## 4. Impact / 영향도
- **성능 향상**: 불필요한 virsh sub-process 실행 및 XML 파싱 제거로 GPU 탐색 속도 단축
- **신뢰성 향상**: 다양한 Linux 배포판 및 NVIDIA 드라이버 버전에서 vGPU 인스턴스 탐색 성공률 제고
- **하위 호환성 유지**: 기존 출력 JSON 포맷 스키마 100% 동일 유지

---

## 5. Patch (Diff)

```patch
--- scripts/vm/hypervisor/kvm/gpudiscovery.sh.org
+++ scripts/vm/hypervisor/kvm/gpudiscovery.sh
@@ -615,32 +615,32 @@
 # Given a PCI address (e.g. "00:02.0"), return its IOMMU group or "null"
 get_iommu_group() {
 	local addr="$1"
-	local xml
-	xml=$(get_nodedev_xml "$addr")
-	local group
-	group=$(echo "$xml" | xmlstarlet sel -t -v "//iommuGroup/@number" 2>/dev/null || true)
-	echo "${group:-null}"
+	local sysfs_addr
+	sysfs_addr=$(normalize_pci_address "$addr")
+	if [[ -L "/sys/bus/pci/devices/$sysfs_addr/iommu_group" ]]; then
+		local gpath
+		gpath=$(readlink "/sys/bus/pci/devices/$sysfs_addr/iommu_group" 2>/dev/null || true)
+		echo "${gpath##*/}"
+	else
+		echo "null"
+	fi
 }
 
 # Given a PCI address, output "TOTALVFS NUMVFS"
 get_sriov_counts() {
 	local addr="$1"
-	local xml
-	xml=$(get_nodedev_xml "$addr")
+	local sysfs_addr
+	sysfs_addr=$(normalize_pci_address "$addr")
 
 	local totalvfs=0
 	local numvfs=0
 
-	if [[ -n "$xml" ]]; then
-		# Check for SR-IOV capability before parsing
-		local cap_xml
-		cap_xml=$(echo "$xml" | xmlstarlet sel -t -c "//capability[@type='virt_functions']" 2>/dev/null || true)
-
-		if [[ -n "$cap_xml" ]]; then
-			totalvfs=$(echo "$cap_xml" | xmlstarlet sel -t -v "/capability/@maxCount" 2>/dev/null || true)
-			numvfs=$(echo "$cap_xml" | xmlstarlet sel -t -v "count(/capability/address)" 2>/dev/null || true)
-		fi
+	if [[ -f "/sys/bus/pci/devices/$sysfs_addr/sriov_totalvfs" ]]; then
+		totalvfs=$(<"/sys/bus/pci/devices/$sysfs_addr/sriov_totalvfs")
+	fi
+	if [[ -f "/sys/bus/pci/devices/$sysfs_addr/sriov_numvfs" ]]; then
+		numvfs=$(<"/sys/bus/pci/devices/$sysfs_addr/sriov_numvfs")
+	fi
 
 	echo "${totalvfs:-0} ${numvfs:-0}"
 }
@@ -648,11 +648,42 @@
 # Given a PCI address, return its NUMA node (or -1 if none)
 get_numa_node() {
 	local addr="$1"
-	local xml
-	xml=$(get_nodedev_xml "$addr")
-	local node
-	node=$(echo "$xml" | xmlstarlet sel -t -v "//numa/@node" 2>/dev/null || true)
-	echo "${node:--1}"
+	local sysfs_addr
+	sysfs_addr=$(normalize_pci_address "$addr")
+	if [[ -f "/sys/bus/pci/devices/$sysfs_addr/numa_node" ]]; then
+		local node
+		node=$(<"/sys/bus/pci/devices/$sysfs_addr/numa_node")
+		echo "${node:--1}"
+	else
+		echo "-1"
+	fi
+}
+
+declare -A global_mdev_parent
+declare -A global_mdev_type
+
+build_mdev_cache() {
+	if [[ -d "/sys/bus/mdev/devices" ]]; then
+		for MDEV_SYS in /sys/bus/mdev/devices/*; do
+			[[ -d "$MDEV_SYS" ]] || continue
+			local m_uuid="${MDEV_SYS##*/}"
+
+			local parent=""
+			if [[ -L "$MDEV_SYS/device" ]]; then
+				parent=$(readlink "$MDEV_SYS/device" 2>/dev/null || true)
+				parent="${parent##*/}"
+			fi
+
+			local mtype=""
+			if [[ -L "$MDEV_SYS/mdev_type" ]]; then
+				mtype=$(readlink "$MDEV_SYS/mdev_type" 2>/dev/null || true)
+				mtype="${mtype##*/}"
+			fi
+
+			global_mdev_parent["$m_uuid"]="$parent"
+			global_mdev_type["$m_uuid"]="$mtype"
+		done
+	fi
 }
 
 # Given a PCI address, return its PCI root (the top‐level bridge ID, e.g.
@@ -775,6 +806,8 @@
 process_mdev_instances() {
 	local mdev_base_path="$1"
 	local bdf="$2"
+	local sysfs_bdf
+	sysfs_bdf=$(normalize_pci_address "$bdf")
 
 	if [[ ! -d "$mdev_base_path" ]]; then
 		return
@@ -783,34 +816,62 @@
 	for PROF_DIR in "$mdev_base_path"/*; do
 		[[ -d "$PROF_DIR" ]] || continue
 
+		local PROF_ID="${PROF_DIR##*/}"
 		local PROFILE_NAME
 		if [[ -f "$PROF_DIR/name" ]]; then
 			PROFILE_NAME=$(<"$PROF_DIR/name")
 		else
-			PROFILE_NAME=$(basename "$PROF_DIR")
+			PROFILE_NAME="$PROF_ID"
 		fi
 
 		parse_and_add_gpu_properties "$PROF_DIR/description"
 
+		local found_uuids=()
+
+		# Option A: $PROF_DIR/devices/*
 		local DEVICE_DIR="$PROF_DIR/devices"
 		if [[ -d "$DEVICE_DIR" ]]; then
 			for UDIR in "$DEVICE_DIR"/*; do
 				[[ -d "$UDIR" ]] || continue
-				local MDEV_UUID
-				MDEV_UUID=$(basename "$UDIR")
+				found_uuids+=("${UDIR##*/}")
+			done
+		fi
 
-				local DOMAIN BUS SLOT FUNC
-				parse_pci_address "$bdf"
+		# Option B: $PROF_DIR/* UUID pattern entries
+		for UDIR in "$PROF_DIR"/*; do
+			[[ -d "$UDIR" ]] || continue
+			local bname="${UDIR##*/}"
+			if [[ "$bname" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]]; then
+				found_uuids+=("$bname")
+			fi
+		done
 
-				local raw
-				raw="${mdev_to_vm[$MDEV_UUID]:-}"
-				local USED_JSON
-				USED_JSON=$(to_json_vm "$raw")
+		# Option C: Global pre-cached mdev lookup
+		for m_uuid in "${!global_mdev_parent[@]}"; do
+			local p_bdf="${global_mdev_parent[$m_uuid]}"
+			local p_type="${global_mdev_type[$m_uuid]}"
+			if [[ "$p_bdf" == "$sysfs_bdf" && "$p_type" == "$PROF_ID" ]]; then
+				found_uuids+=("$m_uuid")
+			fi
+		done
 
-				vlist+=(
-					"{\"mdev_uuid\":\"$MDEV_UUID\",\"profile_name\":$(json_escape "$PROFILE_NAME"),\"max_instances\":$MAX_INSTANCES,\"video_ram\":$VIDEO_RAM,\"max_heads\":$MAX_HEADS,\"max_resolution_x\":$MAX_RESOLUTION_X,\"max_resolution_y\":$MAX_RESOLUTION_Y,\"libvirt_address\":{\"domain\":\"$DOMAIN\",\"bus\":\"$BUS\",\"slot\":\"$SLOT\",\"function\":\"$FUNC\"},\"used_by_vm\":$USED_JSON}")
-			done
-		fi
+		declare -A seen_uuids
+		for MDEV_UUID in "${found_uuids[@]}"; do
+			[[ -n "$MDEV_UUID" ]] || continue
+			[[ -z "${seen_uuids[$MDEV_UUID]:-}" ]] || continue
+			seen_uuids["$MDEV_UUID"]=1
+
+			local DOMAIN BUS SLOT FUNC
+			parse_pci_address "$bdf"
+
+			local raw
+			raw="${mdev_to_vm[$MDEV_UUID]:-}"
+			local USED_JSON
+			USED_JSON=$(to_json_vm "$raw")
+
+			vlist+=(
+				"{\"mdev_uuid\":\"$MDEV_UUID\",\"profile_name\":$(json_escape "$PROFILE_NAME"),\"max_instances\":$MAX_INSTANCES,\"video_ram\":$VIDEO_RAM,\"max_heads\":$MAX_HEADS,\"max_resolution_x\":$MAX_RESOLUTION_X,\"max_resolution_y\":$MAX_RESOLUTION_Y,\"libvirt_address\":{\"domain\":\"$DOMAIN\",\"bus\":\"$BUS\",\"slot\":\"$SLOT\",\"function\":\"$FUNC\"},\"used_by_vm\":$USED_JSON}")
+		done
 	done
 }
 
@@ -818,6 +879,7 @@
 
 # Parse nvidia-smi vgpu profiles once at the beginning
 parse_nvidia_vgpu_profiles
+build_mdev_cache
 
 # `lspci -nnm` keeps the existing output format for devices in PCI domain 0
 # (short "bb:ss.f" form) and includes the domain prefix only for devices on
@@ -907,7 +969,7 @@
 	# === VF instances (SR-IOV / MIG) ===
 	VF_ARRAY="[]"
 	declare -a flist=()
-	if ((TOTALVFS > 0)); then
+	if ((TOTALVFS > 0)) || [[ -e "/sys/bus/pci/devices/$SYSFS_ADDR/virtfn0" ]]; then
 		for VF_LINK in /sys/bus/pci/devices/"$SYSFS_ADDR"/virtfn*; do
 			[[ -L $VF_LINK ]] || continue
 			VF_PATH=$(readlink -f "$VF_LINK")
```
