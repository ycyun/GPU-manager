import uuid
import os
import re
import time
import subprocess
from .gpu_info import GPUInfoManager
from .capacity import CapacityManager
from .cmd_runner import run_cmd
from .resource_lock import GPULockTimeout, gpu_lock, lock_gpu_operation

class MDEVManager:
    @staticmethod
    def get_reusable_mig_instance_ids(
        bus_id: str, profile: dict, mig_profile_id: str, mig_instances: list
    ) -> list:
        """Return existing GI IDs that can host recreated MDEVs."""
        if not isinstance(profile.get("available_instances"), int) or profile["available_instances"] <= 0:
            return []
        matching_gis = [
            item for item in mig_instances
            if str(item.get("mig_profile", "")).lower() == mig_profile_id.lower()
        ]
        if not matching_gis:
            return []
        active_mdevs, snapshot_known = GPUInfoManager.get_active_mdevs_status(bus_id)
        if not snapshot_known:
            return []
        active_count = sum(1 for item in active_mdevs if item.get("type_id") == profile.get("type_id"))
        return [
            item["gpu_instance_id"]
            for item in matching_gis[active_count:]
            if item.get("gpu_instance_id") is not None
        ]

    @staticmethod
    def can_reuse_mig_instance(bus_id: str, profile: dict, mig_profile_id: str, mig_instances: list) -> bool:
        """Return whether an existing GI can host a recreated MDEV."""
        return bool(MDEVManager.get_reusable_mig_instance_ids(
            bus_id, profile, mig_profile_id, mig_instances
        ))

    @staticmethod
    def _rollback_created_gis(smi_gpu_id: str, gi_ids: list) -> dict:
        result = {"gpu_instances": [], "failed": False}
        for gi_id in reversed(gi_ids):
            destroy_ci = run_cmd(["nvidia-smi", "mig", "-dci", "-gi", str(gi_id), "-i", smi_gpu_id])
            ci_success = destroy_ci.returncode == 0 or "No compute instances" in destroy_ci.stdout or "No compute instances" in destroy_ci.stderr
            destroy = None
            gi_success = False
            failed_stage = None
            if ci_success:
                destroy = run_cmd(["nvidia-smi", "mig", "-dgi", "-gi", str(gi_id), "-i", smi_gpu_id])
                gi_success = destroy.returncode == 0 or "No GPU instances" in destroy.stdout or "No GPU instances" in destroy.stderr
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
            if destroy is not None:
                item["gpu_instance_return_code"] = destroy.returncode
            if failed_stage:
                item["failed_stage"] = failed_stage
            result["gpu_instances"].append(item)
            result["failed"] |= not success
        return result

    @staticmethod
    def get_remaining_capacity(gpu_identifier: str, profile_name: str):
        """Return a runtime capacity value when the host exposes sysfs data."""
        target_gpu = GPUInfoManager.find_gpu(gpu_identifier)
        if not target_gpu:
            return None

        profiles = CapacityManager.get_supported_profiles_from_sysfs(target_gpu["bus_id"])
        if not profiles:
            return None

        normalized = profile_name.lower().replace(" ", "").replace("-", "").replace("_", "")
        matched = next(
            (
                profile for profile in profiles
                if profile["profile_name"].lower().replace(" ", "").replace("-", "").replace("_", "") == normalized
                or profile["type_id"].lower() == profile_name.lower()
            ),
            None,
        )
        if not matched:
            return None

        active_mdevs, snapshot_known = GPUInfoManager.get_active_mdevs_status(target_gpu["bus_id"])
        if not snapshot_known:
            return None
        mig_instances = []
        if target_gpu.get("mig_mode", "").lower() == "enabled":
            mig_instances, mig_state_known = GPUInfoManager.get_mig_instances_status(target_gpu["bus_id"])
            if not mig_state_known:
                return None
            mapping_known = True
            if active_mdevs:
                vgpu_map, mapping_known = GPUInfoManager.get_vgpu_mdev_mapping_status(
                    target_gpu["bus_id"]
                )
                if not mapping_known:
                    return None
                for mdev in active_mdevs:
                    mapped = vgpu_map.get(mdev["uuid"].lower())
                    mdev["gpu_instance_id"] = (
                        mapped.get("gpu_instance_id") if mapped else None
                    )
        else:
            mapping_known = None
        remaining = CapacityManager.calculate_remaining(
            target_gpu,
            active_mdevs,
            profiles=profiles,
            mig_instances=mig_instances,
            mdev_mapping_known=mapping_known,
        )
        for profile in remaining:
            if profile["type_id"] == matched["type_id"]:
                return profile.get("remaining_capacity", 0)
        return None

    @staticmethod
    @lock_gpu_operation
    def create_mdev(gpu_identifier: str, profile_name: str, custom_uuid: str = None, persistent: bool = True) -> dict:
        target_gpu = GPUInfoManager.find_gpu(gpu_identifier)
        if not target_gpu:
            return {"status": "error", "message": f"GPU '{gpu_identifier}' not found."}

        bus_id = target_gpu["bus_id"]
        mig_enabled = target_gpu["mig_mode"].lower() == "enabled"
        created_gi_ids = []

        if custom_uuid:
            try:
                uuid.UUID(str(custom_uuid))
            except (ValueError, AttributeError, TypeError):
                return {
                    "status": "error",
                    "code": "invalid_uuid",
                    "message": f"Invalid MDEV UUID '{custom_uuid}'.",
                }

        # Resolve type_id dynamically from host sysfs
        profiles_db = CapacityManager.get_supported_profiles_from_sysfs(bus_id)
        matched_profile = None
        for p in profiles_db:
            pname_norm = p["profile_name"].lower().replace(" ", "").replace("-", "").replace("_", "")
            input_norm = profile_name.lower().replace(" ", "").replace("-", "").replace("_", "")
            if pname_norm == input_norm or p["type_id"].lower() == profile_name.lower():
                matched_profile = p
                break

        if not matched_profile:
            return {"status": "error", "message": f"Profile '{profile_name}' is invalid or not supported on GPU '{bus_id}'."}

        # If target GPU is in MIG Mode, auto-ensure hardware MIG instance exists before starting mdev
        if mig_enabled:
            real_pname = matched_profile["profile_name"]
            p_lower = real_pname.lower().replace("grid_a100-", "").replace("grid a100-", "").strip()
            # Convert "3-20c" format to "3g.20gb"
            m_c = re.match(r"^(\d+)-(\d+)c$", p_lower)
            if m_c:
                mig_profile_id = f"{m_c.group(1)}g.{m_c.group(2)}gb"
            else:
                m_g = re.search(r"(\d+g\.\d+gb)", p_lower)
                mig_profile_id = m_g.group(1) if m_g else p_lower

            # Use GPU index (e.g. "1") for nvidia-smi mig command
            smi_gpu_id = str(target_gpu["index"])
            existing_migs, mig_state_known = GPUInfoManager.get_mig_instances_status(bus_id)
            if not mig_state_known:
                return {
                    "status": "error",
                    "code": "mig_state_unknown",
                    "gpu": bus_id,
                    "message": "Refusing MDEV creation because the existing MIG state could not be inspected.",
                }
            existing_gis = {
                item["gpu_instance_id"]
                for item in existing_migs
                if item.get("gpu_instance_id") is not None
            }
            reusable_gi_ids = MDEVManager.get_reusable_mig_instance_ids(
                bus_id, matched_profile, mig_profile_id, existing_migs
            )
            reuse_existing_gi = bool(reusable_gi_ids)
            if reuse_existing_gi:
                current_migs = existing_migs
            else:
                res_smi = run_cmd(["nvidia-smi", "mig", "-cgi", mig_profile_id, "-C", "-i", smi_gpu_id])
                if res_smi.returncode != 0 and "Already created" not in res_smi.stdout and "Already created" not in res_smi.stderr:
                    err_msg = res_smi.stdout.strip() or res_smi.stderr.strip() or "Insufficient GPU resources"
                    return {"status": "error", "message": f"Hardware MIG instance creation failed: {err_msg}"}
                current_migs, mig_state_known = GPUInfoManager.get_mig_instances_status(bus_id)
                if not mig_state_known:
                    return {
                        "status": "partial_failure",
                        "code": "mig_state_unknown",
                        "gpu": bus_id,
                        "message": "MIG creation completed a hardware command, but the resulting MIG state could not be inspected.",
                    }
            current_gis = {
                item["gpu_instance_id"]
                for item in current_migs
                if item.get("gpu_instance_id") is not None
            }
            created_gi_ids = sorted(current_gis - existing_gis)

        # Determine exact sysfs PCI folder name e.g. 0000:3b:00.4
        sysfs_pci_dir = GPUInfoManager.find_sysfs_mdev_dir(bus_id)
        if not sysfs_pci_dir or not os.path.exists(sysfs_pci_dir):
            result = {
                "status": "error",
                "message": (
                    f"GPU '{bus_id}' has no available SR-IOV Virtual Function interface under '/sys/class/mdev_bus/'. "
                    "Please verify that SR-IOV VFs are enabled via '/usr/lib/nvidia/sriov-manage -e all'."
                )
            }
            if created_gi_ids:
                result["rollback"] = MDEVManager._rollback_created_gis(smi_gpu_id, created_gi_ids)
                if result["rollback"]["failed"]:
                    result["message"] += "; rollback of newly created MIG instances also failed"
            return result

        target_pci_for_mdevctl = os.path.basename(sysfs_pci_dir)
        mdev_uuid = custom_uuid if custom_uuid else str(uuid.uuid4())
        type_id = matched_profile["type_id"]

        # mdevctl define -u UUID -p PARENT_PCI -t TYPE_ID [--auto]
        cmd_define = ["mdevctl", "define", "-u", mdev_uuid, "-p", target_pci_for_mdevctl, "-t", type_id]
        if persistent:
            cmd_define.append("--auto")

        res_define = run_cmd(cmd_define)
        if res_define.returncode != 0:
            result = {"status": "error", "message": f"mdevctl define failed: {res_define.stderr.strip() or res_define.stdout.strip()}"}
            if created_gi_ids:
                result["rollback"] = MDEVManager._rollback_created_gis(smi_gpu_id, created_gi_ids)
            return result

        # mdevctl start -u UUID
        cmd_start = ["mdevctl", "start", "-u", mdev_uuid]
        res_start = run_cmd(cmd_start)
        if res_start.returncode != 0:
            rollback = run_cmd(["mdevctl", "undefine", "-u", mdev_uuid])
            error = res_start.stderr.strip() or res_start.stdout.strip() or "unknown error"
            result = {
                "status": "error",
                "message": f"mdevctl start failed: {error}",
                "mdev_uuid": mdev_uuid,
                "rollback": {
                    "action": "undefine",
                    "status": "success" if rollback.returncode == 0 else "error",
                    "return_code": rollback.returncode,
                },
            }
            if rollback.returncode != 0:
                result["message"] += "; rollback undefine also failed"
            if created_gi_ids:
                gi_rollback = MDEVManager._rollback_created_gis(smi_gpu_id, created_gi_ids)
                result["rollback"]["gpu_instances"] = gi_rollback["gpu_instances"]
                result["rollback"]["gpu_instances_failed"] = gi_rollback["failed"]
                if gi_rollback["failed"]:
                    result["status"] = "partial_failure"
                    result["message"] += "; rollback of newly created MIG instances also failed"
            return result

        mdev_path = os.path.join("/sys/bus/mdev/devices", mdev_uuid)
        return {
            "status": "success",
            "command": "mdev_create",
            "bus_id": bus_id,
            "target_vf_pci": target_pci_for_mdevctl,
            "parent_pci": target_pci_for_mdevctl,
            "profile_name": matched_profile["profile_name"],
            "type_id": type_id,
            "mdev_uuid": mdev_uuid,
            "sysfs_path": mdev_path,
            "persistent": persistent,
            "created_gi_ids": created_gi_ids,
            "reused_mig_instance": reuse_existing_gi if mig_enabled else False,
            "reused_gi_ids": reusable_gi_ids if mig_enabled else [],
            "message": f"Successfully created mdev device ({mdev_uuid}) on GPU {bus_id}."
        }

    @staticmethod
    def cleanup_orphan_gi(bus_id: str, smi_gpu_id: str):
        """Clean up hardware GI instances that have no active mdevs assigned"""
        try:
            # Wait 0.3s for kernel VFIO / sysfs mdev unbind cleanup
            time.sleep(0.3)

            active_mdevs, snapshot_known = GPUInfoManager.get_active_mdevs_status(bus_id)
            if not snapshot_known:
                return {
                    "status": "skipped",
                    "reason": "MDEV state inspection was incomplete; orphan cleanup was not attempted.",
                }
            
            # If all mdevs are gone on this GPU, destroy all GIs
            if len(active_mdevs) == 0:
                # An empty MDEV list is not enough to prove that all hardware
                # MIG state can be inspected. Never treat a failed GI query as
                # an empty GI set before issuing destructive commands.
                res_lgi = run_cmd(["nvidia-smi", "mig", "-lgi", "-i", smi_gpu_id])
                if res_lgi.returncode != 0:
                    return {
                        "status": "skipped",
                        "reason": "MIG instance inspection failed; orphan cleanup was not attempted.",
                        "return_code": res_lgi.returncode,
                    }
                for _ in range(3):
                    res_ci = run_cmd(["nvidia-smi", "mig", "-dci", "-i", smi_gpu_id])
                    ci_ok = (
                        res_ci.returncode == 0
                        or "No compute instances" in res_ci.stdout
                        or "No compute instances" in res_ci.stderr
                    )
                    if not ci_ok:
                        return {
                            "status": "partial_failure",
                            "reason": "MIG compute instance cleanup failed; GPU instance cleanup was not attempted.",
                            "failed_stage": "destroy_compute_instance",
                            "return_code": res_ci.returncode,
                        }
                    res_g = run_cmd(["nvidia-smi", "mig", "-dgi", "-i", smi_gpu_id])
                    if res_g.returncode == 0 or "No GPU instances" in res_g.stdout or "No GPU instances" in res_g.stderr:
                        return {"status": "success"}
                    time.sleep(0.3)
                return {
                    "status": "partial_failure",
                    "reason": "MIG GPU instance cleanup failed after retries.",
                    "failed_stage": "destroy_gpu_instance",
                    "return_code": res_g.returncode,
                }

            # A non-empty MDEV set does not identify which GI owns which device.
            # Never delete a GI based only on aggregate counts.
            return {
                "status": "skipped",
                "reason": "MDEV-to-GI ownership is not established; orphan cleanup was not attempted.",
            }
        except Exception:
            pass

    @staticmethod
    def _find_mdev_parent(mdev_uuid: str):
        base_dir = "/sys/class/mdev_bus"
        if not os.path.exists(base_dir):
            return None
        for entry in os.listdir(base_dir):
            vf_dir = os.path.join(base_dir, entry)
            if os.path.exists(os.path.join(vf_dir, mdev_uuid)):
                return entry
        return None

    @staticmethod
    def delete_mdev(mdev_uuid: str) -> dict:
        target_gpu_bus = MDEVManager._find_mdev_parent(mdev_uuid)
        if not target_gpu_bus:
            vm_mapping, mapping_known = GPUInfoManager.get_mdev_vm_mapping_status()
            normalized_uuid = str(mdev_uuid).lower()
            if not mapping_known:
                return {
                    "status": "error",
                    "code": "mdev_state_unknown",
                    "mdev_uuid": mdev_uuid,
                    "message": f"MDEV {mdev_uuid} cannot be deleted: VM mapping is unavailable.",
                }
            if normalized_uuid in vm_mapping:
                return {
                    "status": "error",
                    "code": "mdev_in_use",
                    "mdev_uuid": mdev_uuid,
                    "used_by_vm": vm_mapping[normalized_uuid],
                    "message": f"MDEV {mdev_uuid} cannot be deleted: VM usage is '{vm_mapping[normalized_uuid]}'.",
                }
            defined, defined_known = GPUInfoManager.get_defined_mdevs_status()
            defined_info = next(
                (value for key, value in defined.items() if str(key).lower() == normalized_uuid),
                None,
            )
            if not defined_known:
                return {
                    "status": "error",
                    "code": "mdev_state_unknown",
                    "mdev_uuid": mdev_uuid,
                    "failed_stage": "list_defined",
                    "message": f"MDEV {mdev_uuid} cannot be deleted: defined MDEV state is unavailable.",
                }
            if defined_info and defined_info.get("parent_pci"):
                target_gpu_bus = defined_info["parent_pci"]
            else:
                return {
                    "status": "error",
                    "code": "mdev_not_found",
                    "mdev_uuid": mdev_uuid,
                    "message": f"MDEV {mdev_uuid} was not found in active sysfs or defined state.",
                }
        try:
            with gpu_lock(target_gpu_bus):
                return MDEVManager._delete_mdev_unlocked(mdev_uuid, target_gpu_bus)
        except GPULockTimeout as exc:
            return {"status": "error", "code": "gpu_lock_timeout", "message": str(exc)}
        except OSError as exc:
            return {
                "status": "error",
                "code": "gpu_lock_error",
                "message": f"Unable to acquire GPU lock: {exc}",
            }

    @staticmethod
    def _delete_mdev_unlocked(mdev_uuid: str, target_gpu_bus: str = None) -> dict:
        # Find which GPU this mdev belongs to before deleting
        target_gpu_index = None
        if target_gpu_bus is None:
            target_gpu_bus = MDEVManager._find_mdev_parent(mdev_uuid)

        if target_gpu_bus:
            gpu_node = GPUInfoManager.find_gpu(target_gpu_bus)
            if gpu_node:
                target_gpu_index = str(gpu_node["index"])
                active_mdevs, snapshot_known = GPUInfoManager.get_active_mdevs_status(target_gpu_bus)
                if not snapshot_known:
                    return {
                        "status": "error",
                        "code": "mdev_state_unknown",
                        "mdev_uuid": mdev_uuid,
                        "message": f"MDEV {mdev_uuid} cannot be deleted: sysfs MDEV state is incomplete.",
                    }
                active_mdev = next(
                    (item for item in active_mdevs
                     if item.get("uuid") == mdev_uuid),
                    None,
                )
                if active_mdev and (
                    active_mdev.get("used_by_vm") or not active_mdev.get("vm_mapping_known", True)
                ):
                    used_by_vm = active_mdev.get("used_by_vm") or "unknown (VM mapping unavailable)"
                    return {
                        "status": "error",
                        "code": "mdev_in_use",
                        "mdev_uuid": mdev_uuid,
                        "used_by_vm": active_mdev.get("used_by_vm"),
                        "message": f"MDEV {mdev_uuid} cannot be deleted: VM usage is '{used_by_vm}'.",
                    }

        # 1. mdevctl stop -u UUID
        cmd_stop = ["mdevctl", "stop", "-u", mdev_uuid]
        res_stop = run_cmd(cmd_stop)
        if res_stop.returncode != 0:
            error = res_stop.stderr.strip() or res_stop.stdout.strip() or "unknown error"
            return {
                "status": "error",
                "code": "mdev_stop_failed",
                "mdev_uuid": mdev_uuid,
                "failed_stage": "stop",
                "return_code": res_stop.returncode,
                "message": f"mdevctl stop failed for {mdev_uuid}: {error}",
            }

        # 2. mdevctl undefine -u UUID
        cmd_undefine = ["mdevctl", "undefine", "-u", mdev_uuid]
        res_undefine = run_cmd(cmd_undefine)
        if res_undefine.returncode != 0:
            error = res_undefine.stderr.strip() or res_undefine.stdout.strip() or "unknown error"
            return {
                "status": "error",
                "code": "mdev_undefine_failed",
                "mdev_uuid": mdev_uuid,
                "failed_stage": "undefine",
                "return_code": res_undefine.returncode,
                "message": f"mdevctl undefine failed for {mdev_uuid}: {error}",
            }

        # 3. Auto-cleanup orphan hardware MIG instances
        orphan_cleanup = None
        if target_gpu_bus and target_gpu_index:
            orphan_cleanup = MDEVManager.cleanup_orphan_gi(target_gpu_bus, target_gpu_index)

        result = {
            "status": "success",
            "command": "mdev_delete",
            "mdev_uuid": mdev_uuid,
            "gpu": target_gpu_bus,
            "message": f"Successfully stopped, undefined mdev device ({mdev_uuid}) and cleaned up associated hardware MIG instances."
        }
        if orphan_cleanup:
            result["orphan_cleanup"] = orphan_cleanup
            if orphan_cleanup.get("status") == "partial_failure":
                result["status"] = "partial_failure"
                result["message"] = f"MDEV {mdev_uuid} was stopped and undefined, but orphan MIG cleanup was incomplete."
        return result

    @staticmethod
    def _preflight_delete_all(gpus: list) -> dict:
        """Validate every target GPU before a multi-GPU destructive action."""
        for gpu in gpus:
            bus_id = gpu["bus_id"]
            active, snapshot_known = GPUInfoManager.get_active_mdevs_status(bus_id)
            if not snapshot_known:
                return {
                    "status": "error",
                    "code": "mdev_state_unknown",
                    "gpu": bus_id,
                    "message": f"Refusing to delete resources on GPU {bus_id}: sysfs MDEV state is incomplete.",
                }
            protected = [
                m for m in active
                if m.get("used_by_vm") or not m.get("vm_mapping_known", True)
            ]
            if protected:
                return {
                    "status": "error",
                    "code": "mdev_in_use",
                    "gpu": bus_id,
                    "protected_mdevs": [
                        {
                            "uuid": m["uuid"],
                            "used_by_vm": m.get("used_by_vm"),
                            "vm_mapping_known": m.get("vm_mapping_known", True),
                        }
                        for m in protected
                    ],
                    "message": f"Refusing to delete resources on GPU {bus_id}: one or more MDEVs are attached to VMs.",
                }

            defined, defined_known = GPUInfoManager.get_defined_mdevs_status()
            if not defined_known:
                return {
                    "status": "error",
                    "code": "mdev_state_unknown",
                    "gpu": bus_id,
                    "failed_stage": "list_defined",
                    "message": "Refusing deletion because defined MDEV state could not be inspected.",
                }

            active_uuids = {m["uuid"] for m in active}
            defined_only = {
                uuid_value for uuid_value, info in defined.items()
                if uuid_value not in active_uuids
                and GPUInfoManager.match_pci(info.get("parent_pci", ""), bus_id)
            }
            if defined_only:
                vm_mapping, mapping_known = GPUInfoManager.get_mdev_vm_mapping_status()
                if not mapping_known:
                    return {
                        "status": "error",
                        "code": "mdev_state_unknown",
                        "gpu": bus_id,
                        "defined_only_mdevs": sorted(defined_only),
                        "message": f"Refusing to delete resources on GPU {bus_id}: VM mapping for defined-only MDEVs is unavailable.",
                    }
                mapped = sorted(uuid_value for uuid_value in defined_only if uuid_value.lower() in vm_mapping)
                if mapped:
                    return {
                        "status": "error",
                        "code": "mdev_in_use",
                        "gpu": bus_id,
                        "protected_mdevs": [
                            {"uuid": uuid_value, "used_by_vm": vm_mapping[uuid_value.lower()]}
                            for uuid_value in mapped
                        ],
                        "message": f"Refusing to delete resources on GPU {bus_id}: defined-only MDEVs are attached to VMs.",
                    }
        return {"status": "success"}

    @staticmethod
    @lock_gpu_operation
    def delete_all(gpu_identifier: str = None) -> dict:
        gpus = GPUInfoManager.get_all_gpus()
        target_gpus = gpus
        if gpu_identifier and gpu_identifier != "all":
            found = GPUInfoManager.find_gpu(gpu_identifier)
            if not found:
                return {"status": "error", "message": f"GPU '{gpu_identifier}' not found."}
            target_gpus = [found]

        cleaned_uuids = []
        failures = []
        target_gpu_ids = [g["bus_id"] for g in target_gpus]
        target_mdev_uuids = []
        if gpu_identifier in (None, "all") and len(target_gpus) > 1:
            preflight = MDEVManager._preflight_delete_all(target_gpus)
            if preflight["status"] != "success":
                preflight["target_gpus"] = target_gpu_ids
                return preflight
        for g in target_gpus:
            bus_id = g["bus_id"]
            smi_gpu_id = str(g["index"])
            mdev_cleanup_failed = False

            # 1. Undefine and stop all active & defined mdevs
            active, snapshot_known = GPUInfoManager.get_active_mdevs_status(bus_id)
            if not snapshot_known:
                return {
                    "status": "error",
                    "code": "mdev_state_unknown",
                    "gpu": bus_id,
                    "message": f"Refusing to delete resources on GPU {bus_id}: sysfs MDEV state is incomplete.",
                }
            active_uuids = {m["uuid"] for m in active}
            target_mdev_uuids.extend(active_uuids)
            protected = [
                m for m in active
                if m.get("used_by_vm") or not m.get("vm_mapping_known", True)
            ]
            if protected:
                return {
                    "status": "error",
                    "code": "mdev_in_use",
                    "gpu": bus_id,
                    "protected_mdevs": [
                        {
                            "uuid": m["uuid"],
                            "used_by_vm": m.get("used_by_vm"),
                            "vm_mapping_known": m.get("vm_mapping_known", True),
                        }
                        for m in protected
                    ],
                    "message": f"Refusing to delete resources on GPU {bus_id}: one or more MDEVs are attached to VMs.",
                }
            # Inspect the complete defined state before issuing any destructive
            # command. A failed query must not leave a half-cleaned GPU.
            defined_uuids = set()
            try:
                res_def = run_cmd(["mdevctl", "list", "--defined"])
                if res_def.returncode != 0:
                    return {
                        "status": "error",
                        "code": "mdev_state_unknown",
                        "target_gpus": target_gpu_ids,
                        "target_mdev_uuids": sorted(set(target_mdev_uuids)),
                        "failed_stage": "list_defined",
                        "return_code": res_def.returncode,
                        "message": "Refusing deletion because defined MDEV state could not be inspected.",
                    }
                for line in res_def.stdout.split("\n"):
                    if line.strip():
                        parts = line.split()
                        u_str = parts[0]
                        p_str = parts[1] if len(parts) > 1 else ""
                        if GPUInfoManager.match_pci(p_str, bus_id):
                            defined_uuids.add(u_str)
            except (OSError, subprocess.SubprocessError) as exc:
                return {
                    "status": "error",
                    "code": "mdev_state_unknown",
                    "target_gpus": target_gpu_ids,
                    "target_mdev_uuids": sorted(set(target_mdev_uuids)),
                    "failed_stage": "list_defined",
                    "message": f"Refusing deletion because defined MDEV state could not be inspected: {exc}",
                }

            defined_only = defined_uuids - active_uuids
            if defined_only:
                vm_mapping, mapping_known = GPUInfoManager.get_mdev_vm_mapping_status()
                if not mapping_known:
                    return {
                        "status": "error",
                        "code": "mdev_state_unknown",
                        "gpu": bus_id,
                        "defined_only_mdevs": sorted(defined_only),
                        "message": f"Refusing to delete resources on GPU {bus_id}: VM mapping for defined-only MDEVs is unavailable.",
                    }
                mapped_defined = sorted(
                    uuid_value for uuid_value in defined_only
                    if uuid_value.lower() in vm_mapping
                )
                if mapped_defined:
                    return {
                        "status": "error",
                        "code": "mdev_in_use",
                        "gpu": bus_id,
                        "protected_mdevs": [
                            {"uuid": uuid_value, "used_by_vm": vm_mapping[uuid_value.lower()]}
                            for uuid_value in mapped_defined
                        ],
                        "message": f"Refusing to delete resources on GPU {bus_id}: defined-only MDEVs are attached to VMs.",
                    }

            target_mdev_uuids.extend(defined_uuids)
            for uuid_value in sorted(active_uuids | defined_uuids):
                stop_result = run_cmd(["mdevctl", "stop", "-u", uuid_value])
                if stop_result.returncode != 0:
                    mdev_cleanup_failed = True
                    failures.append({
                        "uuid": uuid_value,
                        "stop_return_code": stop_result.returncode,
                        "failed_stage": "stop",
                    })
                    continue

                undefine_result = run_cmd(["mdevctl", "undefine", "-u", uuid_value])
                if undefine_result.returncode == 0:
                    cleaned_uuids.append(uuid_value)
                else:
                    mdev_cleanup_failed = True
                    failures.append({
                        "uuid": uuid_value,
                        "stop_return_code": stop_result.returncode,
                        "undefine_return_code": undefine_result.returncode,
                        "failed_stage": "undefine",
                    })

            # 2. Destroy hardware MIG instances if MIG mode Enabled
            if g.get("mig_mode", "").lower() == "enabled" and not mdev_cleanup_failed:
                time.sleep(0.3)
                for _ in range(3):
                    res_ci = run_cmd(["nvidia-smi", "mig", "-dci", "-i", smi_gpu_id])
                    ci_ok = (
                        res_ci.returncode == 0
                        or "No Compute Instances" in res_ci.stdout
                        or "No Compute Instances" in res_ci.stderr
                    )
                    if not ci_ok:
                        failures.append({
                            "stage": "mig_compute_destroy",
                            "gpu": bus_id,
                            "return_code": res_ci.returncode,
                        })
                        break
                    res_d = run_cmd(["nvidia-smi", "mig", "-dgi", "-i", smi_gpu_id])
                    if res_d.returncode == 0 or "No GPU instances" in res_d.stdout or "No GPU instances" in res_d.stderr:
                        break
                    if _ == 2:
                        failures.append({
                            "stage": "mig_destroy",
                            "gpu": bus_id,
                            "return_code": res_d.returncode,
                        })
                    time.sleep(0.3)

        gpu_desc = f"GPU {gpu_identifier}" if gpu_identifier and gpu_identifier != "all" else "all GPUs"
        return {
            "status": "partial_failure" if failures else "success",
            "command": "mdev_delete_all",
            "target_gpus": target_gpu_ids,
            "target_mdev_uuids": sorted(set(target_mdev_uuids)),
            "cleaned_uuids": list(set(cleaned_uuids)),
            "failures": failures,
            "message": f"Successfully destroyed all mdev devices and hardware MIG instances on {gpu_desc}."
            if not failures else
            f"Deleted {len(set(cleaned_uuids))} resource(s) on {gpu_desc}, but some operations failed.",
        }
