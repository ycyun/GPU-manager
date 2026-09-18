import subprocess
import re
from .gpu_info import GPUInfoManager
from .mdev_manager import MDEVManager
from .capacity import CapacityManager
from .cmd_runner import run_cmd
from .resource_lock import lock_gpu_operation

class MIGManager:
    @staticmethod
    def get_dynamic_mig_map(bus_id: str) -> dict:
        mig_map = {}
        profiles = CapacityManager.get_supported_profiles_from_sysfs(bus_id)
        for p in profiles:
            pname = p["profile_name"]
            # Try matching "3g.20gb"
            m = re.search(r"(\d+)g\.(\d+)gb", pname.lower())
            if m:
                raw_key = f"{m.group(1)}g.{m.group(2)}gb"
                mig_map[raw_key] = pname
                continue
            # Try matching "A100-3-20C" -> "3g.20gb"
            m_alt = re.search(r"-(\d+)-(\d+)c", pname.lower())
            if m_alt:
                raw_key = f"{m_alt.group(1)}g.{m_alt.group(2)}gb"
                mig_map[raw_key] = pname
        return mig_map

    @staticmethod
    @lock_gpu_operation
    def set_mig_mode(gpu_identifier: str, enable: bool, reset: bool = True) -> dict:
        target_gpu = GPUInfoManager.find_gpu(gpu_identifier)
        if not target_gpu:
            return {"status": "error", "message": f"GPU '{gpu_identifier}' not found."}
        bus_id = target_gpu["bus_id"]
        smi_gpu_id = str(target_gpu["index"])
        mode_val = "1" if enable else "0"

        # nvidia-smi -i BUS_ID -mig 1/0
        try:
            mode_result = run_cmd(["nvidia-smi", "-i", smi_gpu_id, "-mig", mode_val])
            if mode_result.returncode != 0:
                error = mode_result.stderr.strip() or mode_result.stdout.strip() or "unknown error"
                return {"status": "error", "message": f"Failed to set MIG mode: {error}"}
            if reset:
                reset_result = run_cmd(["nvidia-smi", "--gpu-reset", "-i", smi_gpu_id])
                if reset_result.returncode != 0:
                    error = reset_result.stderr.strip() or reset_result.stdout.strip() or "unknown error"
                    return {"status": "error", "message": f"GPU reset failed after MIG mode change: {error}"}
        except (OSError, subprocess.SubprocessError) as exc:
            return {"status": "error", "message": f"MIG mode command failed: {exc}"}

        refreshed_gpu = GPUInfoManager.find_gpu(bus_id)
        actual_mode = (refreshed_gpu or {}).get("mig_mode", "").lower()
        expected_mode = "enabled" if enable else "disabled"
        if actual_mode != expected_mode:
            return {
                "status": "error",
                "message": f"MIG mode verification failed: expected '{expected_mode}', got '{actual_mode or 'unknown'}'."
            }

        target_mode = "Enabled" if enable else "Disabled"
        return {
            "status": "success",
            "command": "mig_mode_set",
            "bus_id": bus_id,
            "mig_mode": target_mode,
            "gpu_reset_executed": reset,
            "message": f"Successfully set MIG mode to '{target_mode}' on GPU {bus_id}."
        }

    @staticmethod
    @lock_gpu_operation
    def set_gpu_mode(gpu_identifier: str, mode: str, reset: bool = True) -> dict:
        target_gpu = GPUInfoManager.find_gpu(gpu_identifier)
        if not target_gpu:
            return {"status": "error", "message": f"GPU '{gpu_identifier}' not found."}

        bus_id = target_gpu["bus_id"]
        mode_clean = mode.lower().replace("--", "").strip()

        if mode_clean not in {"mig", "vgpu", "passthrough"}:
            return {"status": "error", "message": f"Unknown GPU mode '{mode}'. Choose from 'mig', 'vgpu', 'passthrough'."}

        cleanup = MDEVManager.delete_all(gpu_identifier=bus_id)
        if cleanup.get("status") != "success":
            return cleanup
        if mode_clean == "mig":
            return MIGManager.set_mig_mode(bus_id, enable=True, reset=reset)
        elif mode_clean == "vgpu":
            return MIGManager.set_mig_mode(bus_id, enable=False, reset=reset)
        elif mode_clean == "passthrough":
            res = MIGManager.set_mig_mode(bus_id, enable=False, reset=reset)
            if res.get("status") == "success":
                res["message"] = f"Successfully configured GPU {bus_id} for Direct Passthrough (MIG Disabled & VFIO ready)."
                res["passthrough_ready"] = True
            return res

    @staticmethod
    @lock_gpu_operation
    def create_mig_onestop(gpu_identifier: str, profile_name: str, count: int = 1, persistent: bool = True, raw_mig_only: bool = False) -> dict:
        target_gpu = GPUInfoManager.find_gpu(gpu_identifier)
        if not target_gpu:
            return {"status": "error", "message": f"GPU '{gpu_identifier}' not found."}
        if count < 1:
            return {"status": "error", "message": "Count must be at least 1."}

        bus_id = target_gpu["bus_id"]
        smi_gpu_id = str(target_gpu["index"])

        # 1. Normalize profile input e.g. "GRID A100-3-20C", "3g.20gb", "nvidia-475"
        real_pname = profile_name
        profiles_db = CapacityManager.get_supported_profiles_from_sysfs(bus_id)
        for p in profiles_db:
            pname_norm = p["profile_name"].lower().replace(" ", "").replace("-", "").replace("_", "")
            input_norm = profile_name.lower().replace(" ", "").replace("-", "").replace("_", "")
            if pname_norm == input_norm or p["type_id"].lower() == profile_name.lower():
                real_pname = p["profile_name"]
                break

        if not raw_mig_only:
            remaining = MDEVManager.get_remaining_capacity(bus_id, profile_name)
            if remaining is not None and count > remaining:
                return {
                    "status": "error",
                    "code": "capacity_exceeded",
                    "bus_id": bus_id,
                    "requested_count": count,
                    "remaining_capacity": remaining,
                    "message": (
                        f"Requested {count} MDEV(s), but only {remaining} "
                        f"instance(s) of profile '{profile_name}' remain."
                    ),
                }

        input_lower = real_pname.lower().strip()
        
        # Extract raw MIG profile (e.g. 3g.20gb)
        raw_mig_profile = input_lower.replace("grid_a100-", "").replace("grid a100-", "")
        # Convert "3-20c" or "1-10c" format to "3g.20gb", "1g.10gb"
        if re.match(r"^\d+-\d+c$", raw_mig_profile):
            p1, p2 = raw_mig_profile.split("-")
            raw_mig_profile = f"{p1}g.{p2[:-1]}gb"

        m = re.search(r"(\d+g\.\d+gb)", raw_mig_profile)
        if m:
            raw_mig_profile = m.group(1)

        # Keep the pre-existing GI set so rollback never removes another workload's GI.
        existing_migs, mig_state_known = GPUInfoManager.get_mig_instances_status(bus_id)
        if not mig_state_known:
            return {
                "status": "error",
                "code": "mig_state_unknown",
                "bus_id": bus_id,
                "message": "Refusing MIG creation because the existing MIG state could not be inspected.",
            }
        existing_gis = {
            item.get("gpu_instance_id")
            for item in existing_migs
            if item.get("gpu_instance_id") is not None
        }

        # 2. Create a new GI unless a free VF can reuse an existing GI.
        reuse_existing_gi = False
        reused_gi_ids = []
        if not raw_mig_only:
            matched_profile = next(
                (p for p in profiles_db if p["profile_name"] == real_pname), None
            )
            if matched_profile:
                reused_gi_ids = MDEVManager.get_reusable_mig_instance_ids(
                    bus_id, matched_profile, raw_mig_profile, existing_migs
                )
                reuse_existing_gi = bool(reused_gi_ids)
        if reuse_existing_gi:
            current_migs = existing_migs
        else:
            res_smi = run_cmd(["nvidia-smi", "mig", "-cgi", raw_mig_profile, "-C", "-i", smi_gpu_id])
            if res_smi.returncode != 0 and "Already created" not in res_smi.stdout and "Already created" not in res_smi.stderr:
                error = res_smi.stderr.strip() or res_smi.stdout.strip() or "unknown error"
                return {"status": "error", "message": f"Hardware MIG instance creation failed: {error}"}

            current_migs, mig_state_known = GPUInfoManager.get_mig_instances_status(bus_id)
            if not mig_state_known:
                return {
                    "status": "partial_failure",
                    "code": "mig_state_unknown",
                    "bus_id": bus_id,
                    "message": "MIG creation completed a hardware command, but the resulting MIG state could not be inspected.",
                }
        current_gis = {
            item.get("gpu_instance_id")
            for item in current_migs
            if item.get("gpu_instance_id") is not None
        }
        created_gi_ids = sorted(current_gis - existing_gis)
        compute_by_gi = {
            item["gpu_instance_id"]: item.get("compute_instance_id")
            for item in current_migs
            if item.get("gpu_instance_id") is not None
        }

        created_items = []
        for i in range(count):
            if not raw_mig_only:
                # 3. Create corresponding vGPU mdev with mdevctl --auto
                mdev_res = MDEVManager.create_mdev(bus_id, profile_name, persistent=persistent)
                if mdev_res.get("status") == "error":
                    rollback = MIGManager._rollback_created_resources(
                        smi_gpu_id, created_items, created_gi_ids
                    )
                    return {
                        "status": "partial_failure" if rollback["failed"] else "error",
                        "bus_id": bus_id,
                        "created_items": created_items,
                        "error": mdev_res,
                        "rollback": rollback,
                        "message": "MIG/MDEV creation failed; newly created resources were rolled back.",
                    }

                created_items.append({
                    "gpu_instance_id": (
                        reused_gi_ids[i] if i < len(reused_gi_ids)
                        else created_gi_ids[i] if i < len(created_gi_ids)
                        else None
                    ),
                    "compute_instance_id": compute_by_gi.get(
                        created_gi_ids[i] if i < len(created_gi_ids) else None
                    ),
                    "mig_profile": raw_mig_profile,
                    "vGPU_profile": mdev_res.get("profile_name", profile_name),
                    "mdev_type_id": mdev_res.get("type_id", "unknown"),
                    "mdev_uuid": mdev_res.get("mdev_uuid"),
                    "sysfs_path": mdev_res.get("sysfs_path"),
                    "persistent": persistent
                })
            else:
                created_items.append({
                    "gpu_instance_id": created_gi_ids[i] if i < len(created_gi_ids) else None,
                    "compute_instance_id": compute_by_gi.get(
                        created_gi_ids[i] if i < len(created_gi_ids) else None
                    ),
                    "mig_profile": raw_mig_profile,
                    "raw_mig_only": True
                })

        return {
            "status": "success",
            "command": "mig_create",
            "bus_id": bus_id,
            "created_items": created_items,
            "reused_gi_ids": reused_gi_ids,
            "message": f"Successfully created MIG instance(s) ({raw_mig_profile}) and registered persistent vGPU mdev(s) on GPU {bus_id}."
        }

    @staticmethod
    def _rollback_created_resources(smi_gpu_id: str, created_items: list, created_gi_ids: list) -> dict:
        rollback = {"mdevs": [], "gpu_instances": [], "failed": False}
        for item in reversed(created_items):
            mdev_uuid = item.get("mdev_uuid")
            if not mdev_uuid:
                continue
            stop_result = run_cmd(["mdevctl", "stop", "-u", mdev_uuid])
            stop_ok = (
                stop_result.returncode == 0
                or "No device" in (stop_result.stdout or "")
                or "not found" in (stop_result.stderr or "").lower()
            )
            item_result = {
                "uuid": mdev_uuid,
                "status": "error" if not stop_ok else "success",
                "stop_return_code": stop_result.returncode,
            }
            if not stop_ok:
                item_result["failed_stage"] = "stop"
                rollback["mdevs"].append(item_result)
                rollback["failed"] = True
                continue

            undefine_result = run_cmd(["mdevctl", "undefine", "-u", mdev_uuid])
            success = undefine_result.returncode == 0
            item_result["status"] = "success" if success else "error"
            item_result["undefine_return_code"] = undefine_result.returncode
            if not success:
                item_result["failed_stage"] = "undefine"
            rollback["mdevs"].append(item_result)
            rollback["failed"] |= not success

        for gi_id in reversed(created_gi_ids):
            destroy_ci = run_cmd(["nvidia-smi", "mig", "-dci", "-gi", str(gi_id), "-i", smi_gpu_id])
            ci_success = destroy_ci.returncode == 0 or "No compute instances" in destroy_ci.stdout or "No compute instances" in destroy_ci.stderr
            result = None
            gi_success = False
            failed_stage = None
            if ci_success:
                result = run_cmd(["nvidia-smi", "mig", "-dgi", "-gi", str(gi_id), "-i", smi_gpu_id])
                gi_success = result.returncode == 0 or "No GPU instances" in result.stdout or "No GPU instances" in result.stderr
                if not gi_success:
                    failed_stage = "destroy_gpu_instance"
            else:
                failed_stage = "destroy_compute_instance"
            success = ci_success and gi_success
            item = {
                "gi_id": gi_id,
                "status": "success" if success else "error",
                "compute_instance_return_code": destroy_ci.returncode,
            }
            if result is not None:
                item["gpu_instance_return_code"] = result.returncode
            if failed_stage:
                item["failed_stage"] = failed_stage
            rollback["gpu_instances"].append(item)
            rollback["failed"] |= not success
        return rollback

    @staticmethod
    @lock_gpu_operation
    def destroy_mig(gpu_identifier: str, gi_id: int = None, destroy_all: bool = False) -> dict:
        target_gpu = GPUInfoManager.find_gpu(gpu_identifier)
        if not target_gpu:
            return {"status": "error", "message": f"GPU '{gpu_identifier}' not found."}
        if (gi_id is None) == (not destroy_all):
            return {"status": "error", "message": "Specify exactly one of gi_id or destroy_all."}

        bus_id = target_gpu["bus_id"]
        smi_gpu_id = str(target_gpu["index"])

        mig_instances, mig_state_known = GPUInfoManager.get_mig_instances_status(bus_id)
        if not mig_state_known:
            return {
                "status": "error",
                "code": "mig_state_unknown",
                "bus_id": bus_id,
                "target_gi_ids": [gi_id] if gi_id is not None else [],
                "message": f"Refusing MIG destroy on GPU {bus_id}: MIG state could not be inspected.",
            }

        cleaned_uuids = []
        target_gi_ids = [gi_id] if gi_id is not None else []
        # A targeted GI cannot safely infer its MDEV ownership from counts alone.
        # Use NVIDIA's vGPU query when MDEVs are present so only proven target
        # GI owners can be cleaned. Unknown ownership blocks the operation.
        if destroy_all:
            active_mdevs, snapshot_known = GPUInfoManager.get_active_mdevs_status(bus_id)
            if not snapshot_known:
                return {
                    "status": "error",
                    "code": "mdev_state_unknown",
                    "bus_id": bus_id,
                    "message": f"Refusing destroy-all on GPU {bus_id}: sysfs MDEV state is incomplete.",
                }
            protected = [
                m for m in active_mdevs
                if m.get("used_by_vm") or not m.get("vm_mapping_known", True)
            ]
            if protected:
                return {
                    "status": "error",
                    "code": "mdev_in_use",
                    "bus_id": bus_id,
                    "protected_mdevs": [
                        {
                            "uuid": m["uuid"],
                            "used_by_vm": m.get("used_by_vm"),
                            "vm_mapping_known": m.get("vm_mapping_known", True),
                        }
                        for m in protected
                    ],
                    "message": f"Refusing destroy-all on GPU {bus_id}: one or more MDEVs are attached to VMs.",
                }
            all_uuids_to_clean = {m["uuid"] for m in active_mdevs}
            target_gi_ids = [
                item["gpu_instance_id"]
                for item in mig_instances
                if item.get("gpu_instance_id") is not None
            ]

            try:
                res_def = run_cmd(["mdevctl", "list", "--defined"])
                if res_def.returncode != 0:
                    return {
                        "status": "error",
                        "code": "mdev_state_unknown",
                        "bus_id": bus_id,
                        "target_gi_ids": target_gi_ids,
                        "message": "Refusing destroy-all because defined MDEV state could not be inspected.",
                        "return_code": res_def.returncode,
                    }
                for line in res_def.stdout.split("\n"):
                    if line.strip():
                        parts = line.split()
                        dev_uuid = parts[0]
                        parent_pci = parts[1] if len(parts) > 1 else ""
                        if GPUInfoManager.match_pci(parent_pci, bus_id):
                            all_uuids_to_clean.add(dev_uuid)
            except (OSError, subprocess.SubprocessError):
                return {"status": "error", "message": "Unable to inspect defined MDEVs before destroy-all."}

            for m_uuid in all_uuids_to_clean:
                stop_result = run_cmd(["mdevctl", "stop", "-u", m_uuid])
                if stop_result.returncode != 0:
                    return {
                        "status": "partial_failure" if cleaned_uuids else "error",
                        "code": "mdev_stop_failed",
                        "bus_id": bus_id,
                        "target_gi_ids": target_gi_ids,
                        "cleaned_uuids": cleaned_uuids,
                        "failed_uuid": m_uuid,
                        "failed_stage": "stop",
                        "return_code": stop_result.returncode,
                        "message": f"Failed to stop MDEV {m_uuid} before destroy-all.",
                    }
                undefine_result = run_cmd(["mdevctl", "undefine", "-u", m_uuid])
                if undefine_result.returncode != 0:
                    return {
                        "status": "partial_failure" if cleaned_uuids else "error",
                        "code": "mdev_undefine_failed",
                        "bus_id": bus_id,
                        "target_gi_ids": target_gi_ids,
                        "cleaned_uuids": cleaned_uuids,
                        "failed_uuid": m_uuid,
                        "failed_stage": "undefine",
                        "return_code": undefine_result.returncode,
                        "message": f"Failed to undefine MDEV {m_uuid} during destroy-all.",
                    }
                cleaned_uuids.append(m_uuid)
        else:
            active_mdevs, snapshot_known = GPUInfoManager.get_active_mdevs_status(bus_id)
            if not snapshot_known:
                return {
                    "status": "error",
                    "code": "mdev_state_unknown",
                    "bus_id": bus_id,
                    "target_gi_ids": target_gi_ids,
                    "message": f"Refusing targeted destroy on GPU {bus_id}: sysfs MDEV state is incomplete.",
                }
            if active_mdevs:
                mdev_gi_map, mapping_known = GPUInfoManager.get_vgpu_mdev_mapping_status(bus_id)
                if not mapping_known:
                    return {
                        "status": "error",
                        "code": "mdev_gi_mapping_unknown",
                        "bus_id": bus_id,
                        "target_gi_ids": target_gi_ids,
                        "message": f"Refusing targeted destroy on GPU {bus_id}: MDEV-to-GI mapping is unavailable.",
                    }
                unresolved = [m["uuid"] for m in active_mdevs if m["uuid"].lower() not in mdev_gi_map]
                unresolved_protected = [
                    m for m in active_mdevs
                    if m["uuid"] in unresolved and (
                        m.get("used_by_vm") or not m.get("vm_mapping_known", True)
                    )
                ]
                if unresolved_protected:
                    return {
                        "status": "error",
                        "code": "mdev_gi_mapping_unknown",
                        "bus_id": bus_id,
                        "target_gi_ids": target_gi_ids,
                        "unresolved_mdevs": [m["uuid"] for m in unresolved_protected],
                        "message": f"Refusing targeted destroy on GPU {bus_id}: ownership is unknown for one or more protected MDEVs.",
                    }
                target_mdevs = [
                    m for m in active_mdevs
                    if m["uuid"].lower() in mdev_gi_map
                    and mdev_gi_map[m["uuid"].lower()].get("gpu_instance_id") == gi_id
                ]
                protected = [
                    m for m in target_mdevs
                    if m.get("used_by_vm") or not m.get("vm_mapping_known", True)
                ]
                if protected:
                    return {
                        "status": "error",
                        "code": "mdev_in_use",
                        "bus_id": bus_id,
                        "target_gi_ids": target_gi_ids,
                        "protected_mdevs": [m["uuid"] for m in protected],
                        "message": f"Refusing targeted destroy of GI {gi_id}: one or more mapped MDEVs are attached to VMs.",
                    }
                for mdev in target_mdevs:
                    cleanup_result = MDEVManager.delete_mdev(mdev["uuid"])
                    if cleanup_result.get("status") != "success":
                        return {
                            "status": "error",
                            "code": "mdev_cleanup_failed",
                            "bus_id": bus_id,
                            "target_gi_ids": target_gi_ids,
                            "cleaned_uuids": cleaned_uuids,
                            "error": cleanup_result,
                            "message": f"Unable to clean MDEV {mdev['uuid']} before destroying GI {gi_id}.",
                        }
                    cleaned_uuids.append(mdev["uuid"])

        # 2. Destroy hardware Compute Instances (-dci) first, then GPU Instances (-dgi)
        res_dgi = None
        try:
            if destroy_all:
                res_dci = run_cmd(["nvidia-smi", "mig", "-dci", "-i", smi_gpu_id])
                if res_dci.returncode != 0 and "No Compute Instances" not in res_dci.stdout and "No Compute Instances" not in res_dci.stderr:
                    err = res_dci.stderr.strip() or res_dci.stdout.strip() or "unknown error"
                    return {
                        "status": "error",
                        "code": "mig_compute_destroy_failed",
                        "bus_id": bus_id,
                        "target_gi_ids": target_gi_ids,
                        "cleaned_uuids": cleaned_uuids,
                        "message": f"Failed to destroy compute instances: {err}",
                    }
                res_dgi = run_cmd(["nvidia-smi", "mig", "-dgi", "-i", smi_gpu_id])
            elif gi_id is not None:
                if not any(item.get("gpu_instance_id") == gi_id for item in mig_instances):
                    return {"status": "error", "message": f"GPU instance {gi_id} was not found on GPU {bus_id}."}
                res_dci = run_cmd(["nvidia-smi", "mig", "-dci", "-gi", str(gi_id), "-i", smi_gpu_id])
                if res_dci.returncode != 0 and "No Compute Instances" not in res_dci.stdout and "No Compute Instances" not in res_dci.stderr:
                    err = res_dci.stderr.strip() or res_dci.stdout.strip() or "unknown error"
                    return {
                        "status": "error",
                        "code": "mig_compute_destroy_failed",
                        "bus_id": bus_id,
                        "target_gi_ids": target_gi_ids,
                        "cleaned_uuids": cleaned_uuids,
                        "message": f"Failed to destroy compute instances for GI {gi_id}: {err}",
                    }
                res_dgi = run_cmd(["nvidia-smi", "mig", "-dgi", "-gi", str(gi_id), "-i", smi_gpu_id])
        except (OSError, subprocess.SubprocessError) as exc:
            return {"status": "error", "message": f"MIG destroy command failed: {exc}"}

        if res_dgi and res_dgi.returncode != 0 and "No GPU instances found" not in res_dgi.stdout and "No GPU instances found" not in res_dgi.stderr:
            err = res_dgi.stdout.strip() or res_dgi.stderr.strip()
            return {
                "status": "partial_failure" if cleaned_uuids else "error",
                "code": "mig_gpu_destroy_failed",
                "bus_id": bus_id,
                "target_gi_ids": target_gi_ids,
                "cleaned_uuids": cleaned_uuids,
                "failed_stage": "destroy_gpu_instance",
                "return_code": res_dgi.returncode,
                "message": f"Failed to destroy MIG instances: {err or 'unknown error'}",
            }

        return {
            "status": "success",
            "command": "mig_destroy",
            "bus_id": bus_id,
            "target_gi_ids": target_gi_ids,
            "cleaned_uuids": cleaned_uuids,
            "target_gi_id": gi_id,
            "message": (
                f"Successfully destroyed MIG instance {gi_id} on GPU {bus_id}; MDEVs were left untouched."
                if gi_id is not None else
                f"Successfully destroyed all MIG instances and cleaned up associated mdev devices on GPU {bus_id}."
            )
        }
