import os
import glob
import re
import subprocess
from .gpu_info import GPUInfoManager

class CapacityManager:
    @staticmethod
    def get_supported_profiles_from_sysfs(bus_id: str, base_dir: str = "/sys/class/mdev_bus") -> list:
        if not os.path.exists(base_dir):
            return []

        # Find ALL matching VF directories under /sys/class/mdev_bus/
        matched_vf_dirs = []
        for entry in sorted(os.listdir(base_dir)):
            if GPUInfoManager.match_pci(entry, bus_id):
                matched_vf_dirs.append(os.path.join(base_dir, entry))

        if not matched_vf_dirs:
            return []

        # Collect profiles and sum available_instances across all VFs
        type_data = {}
        for vf_dir in matched_vf_dirs:
            supp_dir = os.path.join(vf_dir, "mdev_supported_types")
            if not os.path.exists(supp_dir):
                continue

            for type_id in sorted(os.listdir(supp_dir)):
                tpath = os.path.join(supp_dir, type_id)
                name_file = os.path.join(tpath, "name")
                desc_file = os.path.join(tpath, "description")
                avail_file = os.path.join(tpath, "available_instances")

                if not os.path.exists(name_file) or not os.path.exists(desc_file):
                    continue

                try:
                    with open(name_file, 'r') as f:
                        pname = f.read().strip()
                    with open(desc_file, 'r') as f:
                        desc = f.read().strip()
                    
                    avail_cnt = 0
                    if os.path.exists(avail_file):
                        with open(avail_file, 'r') as f:
                            avail_cnt = int(f.read().strip())
                except Exception:
                    continue

                if type_id not in type_data:
                    mem_m = re.search(r"framebuffer=(\d+)M", desc)
                    max_m = re.search(r"max_instance=(\d+)", desc)
                    memory_mb = int(mem_m.group(1)) if mem_m else 0
                    max_inst = int(max_m.group(1)) if max_m else 1

                    type_data[type_id] = {
                        "profile_name": pname,
                        "type_id": type_id,
                        "memory_mb": memory_mb,
                        "max_instances": max_inst,
                        "max_instances_total": max_inst,
                        "vf_count": 1,
                        "available_instances": avail_cnt,
                        "description": desc
                    }
                else:
                    type_data[type_id]["max_instances_total"] += max_inst
                    type_data[type_id]["vf_count"] += 1
                    type_data[type_id]["available_instances"] += avail_cnt

        return list(type_data.values())

    @classmethod
    def calculate_remaining(
        cls,
        gpu_node: dict,
        active_mdevs: list,
        profiles: list = None,
        mig_instances: list = None,
        mdev_mapping_known: bool = None,
    ) -> list:
        bus_id = gpu_node["bus_id"]
        free_mem = gpu_node.get("free_memory_mb", 40960)
        mig_enabled = gpu_node.get("mig_mode", "Disabled").lower() == "enabled"

        # 1. Dynamic inspection from host sysfs / mdevctl
        all_profiles = (
            profiles
            if profiles is not None
            else cls.get_supported_profiles_from_sysfs(bus_id)
        )

        # 2. Filter profiles based on MIG Mode
        filtered_profiles = []
        if all_profiles:
            for p in all_profiles:
                pname = p["profile_name"]
                # MIG profiles contain e.g. "-1-", "-2-", "-3-", "-4-", "-7-" or "1g.", "2g."
                is_mig_profile = bool(re.search(r"-\d+-\d+c|grid_\w+-\d+g\.", pname.lower())) or "cme" in pname.lower()
                if mig_enabled and is_mig_profile:
                    filtered_profiles.append(p)
                elif not mig_enabled and not is_mig_profile:
                    filtered_profiles.append(p)
            profiles_db = filtered_profiles
        else:
            # Without runtime sysfs profiles there is no safe capacity claim.
            profiles_db = []

        total_gpu_mem = gpu_node.get("total_memory_mb", 40960)

        # Count active instances, allocated memory, and used slices per profile
        created_counts = {}
        allocated_mdev_mem = 0
        mdev_used_slices = 0
        unmapped_mdev_mem = 0
        unmapped_mdev_slices = 0

        # Mapping of profile/type_id to memory_mb to calculate allocated_mdev_mem accurately
        profile_mem_map = {
            "nvidia-468": 4096, "nvidia-469": 5120, "nvidia-470": 8192, "nvidia-471": 10240,
            "nvidia-472": 20480, "nvidia-473": 40960, "nvidia-474": 5120, "nvidia-475": 10240,
            "nvidia-476": 20480, "nvidia-477": 20480, "nvidia-478": 40960, "nvidia-1053": 10240, "nvidia-706": 5120
        }

        for mdev in active_mdevs:
            tid = mdev.get("type_id")
            pname = mdev.get("profile_name", "")
            if tid:
                created_counts[tid] = created_counts.get(tid, 0) + 1
                # Deduct allocated VRAM memory
                m_bytes = profile_mem_map.get(tid, 0)
                if m_bytes == 0:
                    m_mb = re.search(r"(\d+)c|(\d+)gb", pname.lower())
                    if m_mb:
                        val = int(m_mb.group(1) or m_mb.group(2))
                        m_bytes = val * 1024 if val <= 40 else val
                allocated_mdev_mem += m_bytes

            # Extract slice count e.g. "GRID A100-3-20C" -> 3 slices
            mdev_slices = 0
            m_slice = re.search(r"(\d+)g|a100-(\d+)-", pname.lower())
            if m_slice:
                s_val = int(m_slice.group(1) or m_slice.group(2))
                mdev_slices = s_val

            if mig_enabled and mdev_mapping_known is True:
                # A mapped vGPU MDEV consumes resources inside its GI. Count
                # it only through the hardware GI reservation below.
                if mdev.get("gpu_instance_id") is None:
                    unmapped_mdev_mem += m_bytes
                    unmapped_mdev_slices += mdev_slices
            else:
                # Preserve the legacy fallback for callers that do not supply
                # a mapping snapshot; CLI callers provide an explicit status.
                mdev_used_slices += mdev_slices

        # Also factor in hardware GI instances when in MIG mode
        hardware_gi_slices = 0
        hardware_gi_mem = 0
        if mig_enabled:
            mig_insts = (
                mig_instances
                if mig_instances is not None
                else GPUInfoManager.get_mig_instances(bus_id)
            )
            for gi in mig_insts:
                prof = gi.get("mig_profile", "")
                m_gi = re.search(r"(\d+)g", prof.lower())
                if m_gi:
                    hardware_gi_slices += int(m_gi.group(1))
                mem_gi = re.search(r"(\d+)gb", prof.lower())
                if mem_gi:
                    hardware_gi_mem += int(mem_gi.group(1)) * 1024

        if mig_enabled and mdev_mapping_known is True:
            total_used_slices = hardware_gi_slices + unmapped_mdev_slices
            allocated_mdev_mem = unmapped_mdev_mem
            effective_free_mem = max(0, total_gpu_mem - hardware_gi_mem - allocated_mdev_mem)
        else:
            # Without an explicit mapping snapshot, avoid claiming more
            # resources than either independent view reports as consumed.
            total_used_slices = max(mdev_used_slices, hardware_gi_slices)
            effective_free_mem = max(0, total_gpu_mem - allocated_mdev_mem)

        # Calculate effective free memory by deducting created mdev VRAM

        # A100 Total GPU Slices = 7
        total_gpu_slices = 7
        free_slices = max(0, total_gpu_slices - total_used_slices)

        if mig_enabled:
            gpu_node["total_slices"] = total_gpu_slices
            gpu_node["free_slices"] = free_slices
        else:
            gpu_node["total_slices"] = "N/A"
            gpu_node["free_slices"] = "N/A"

        result = []
        for p in profiles_db:
            pname = p["profile_name"]
            tid = p["type_id"]
            created = created_counts.get(tid, 0)
            # max_instances is per VF in the NVIDIA sysfs description. Use the
            # aggregate when profiles were collected from multiple VFs.
            max_inst = p.get("max_instances_total", p["max_instances"])
            mem_req = p["memory_mb"]

            if mig_enabled:
                # Extract required slices for this profile
                m_s = re.search(r"(\d+)g|a100-(\d+)-", pname.lower())
                req_slice = int(m_s.group(1) or m_s.group(2)) if m_s else 1

                slice_cap = free_slices // req_slice
                mem_cap = effective_free_mem // mem_req if mem_req > 0 else 0
                limit_cap = max(0, max_inst - created)
                sysfs_cap = p.get("available_instances")
                # A deleted MDEV can leave a reusable hardware GI behind.
                # A positive runtime sysfs slot is the host's direct evidence
                # that this profile can be recreated even when aggregate GI
                # slices temporarily look fully reserved.
                if isinstance(sysfs_cap, int) and sysfs_cap > 0:
                    if slice_cap == 0:
                        slice_cap = sysfs_cap
                    if mem_cap == 0:
                        mem_cap = sysfs_cap

                remaining = min(limit_cap, slice_cap, mem_cap)
                if isinstance(sysfs_cap, int):
                    remaining = min(remaining, max(0, sysfs_cap))

                reason = ""
                if remaining == 0:
                    if created >= max_inst:
                        reason = "Max instances reached"
                    elif free_slices < req_slice:
                        reason = "Insufficient GPU slices"
                    elif effective_free_mem < mem_req:
                        reason = "Insufficient GPU memory"
            else:
                mem_cap = effective_free_mem // mem_req if mem_req > 0 else 0
                limit_cap = max(0, max_inst - created)
                remaining = min(limit_cap, mem_cap)
                sysfs_cap = p.get("available_instances")
                if isinstance(sysfs_cap, int):
                    remaining = min(remaining, max(0, sysfs_cap))

                reason = ""
                if remaining == 0:
                    if created >= max_inst:
                        reason = "Max instances reached"
                    elif effective_free_mem < mem_req:
                        reason = "Insufficient GPU memory"

            result.append({
                "profile_name": pname,
                "type_id": tid,
                "num_slices": req_slice if mig_enabled else "N/A",
                "memory_mb": mem_req,
                "max_instances": max_inst,
                "created_count": created,
                "remaining_capacity": remaining,
                "reason": reason
            })
        return result
