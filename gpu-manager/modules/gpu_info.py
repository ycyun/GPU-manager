import os
import glob
import re
import json
import csv
import io
import subprocess
from .cmd_runner import run_cmd

class GPUInfoManager:
    @staticmethod
    def normalize_pci(pci_str: str) -> str:
        pci_str = str(pci_str).strip().lower()
        parts = pci_str.split(":")
        if len(parts) == 3: # domain:bus:slot.func
            domain, bus, slot_func = parts
            domain = domain.lstrip('0').zfill(4)
            return f"{domain}:{bus}:{slot_func}"
        elif len(parts) == 2: # bus:slot.func
            return f"0000:{parts[0]}:{parts[1]}"
        return pci_str

    @staticmethod
    def match_pci(vf_pci: str, physical_bus_id: str) -> bool:
        """Match a VF to its physical GPU without conflating PCI domains.

        SR-IOV VFs legitimately use a different function number than the
        physical function, so function is ignored. Domain and bus/slot remain
        part of the identity.
        """
        if ":" not in str(vf_pci) or ":" not in str(physical_bus_id):
            return False
        norm_vf = GPUInfoManager.normalize_pci(vf_pci)
        norm_phy = GPUInfoManager.normalize_pci(physical_bus_id)
        vf_parts = norm_vf.split(":")
        phy_parts = norm_phy.split(":")
        if len(vf_parts) < 3 or len(phy_parts) < 3:
            return False
        vf_domain = vf_parts[0]
        phy_domain = phy_parts[0]
        vf_bus_slot = vf_parts[1] + ":" + vf_parts[2].split(".")[0]
        phy_bus_slot = phy_parts[1] + ":" + phy_parts[2].split(".")[0]
        return vf_domain == phy_domain and vf_bus_slot == phy_bus_slot

    @staticmethod
    def find_gpu(gpu_identifier: str) -> dict:
        all_gpus = GPUInfoManager.get_all_gpus()
        gpu_id_str = str(gpu_identifier).strip().lower()
        for g in all_gpus:
            # 1. Match index e.g. "0", "1"
            if str(g["index"]).strip() == gpu_id_str or (gpu_id_str.isdigit() and g["index"] == int(gpu_id_str)):
                return g
            # 2. Match exact bus_id e.g. "00000000:d8:00.0"
            if g["bus_id"].lower() == gpu_id_str:
                return g
            # 3. Match normalized PCI e.g. 00000000:d8:00.0 vs 0000:d8:00.0
            if GPUInfoManager.match_pci(g["bus_id"], gpu_id_str):
                return g
        return None

    @staticmethod
    def get_all_gpus() -> list:
        return GPUInfoManager.get_all_gpus_result()["gpus"]

    @staticmethod
    def get_all_gpus_result() -> dict:
        cmd = [
            "nvidia-smi",
            "--query-gpu=index,pci.bus_id,name,temperature.gpu,power.draw,power.limit,memory.total,memory.used,memory.free,mig.mode.current",
            "--format=csv,noheader,nounits"
        ]
        try:
            res = run_cmd(cmd)
            if res.returncode != 0:
                error = res.stderr.strip() or res.stdout.strip() or "nvidia-smi failed"
                return {"status": "error", "code": "gpu_query_failed", "gpus": [], "message": error}
            rows = csv.reader(io.StringIO(res.stdout), skipinitialspace=True)
        except OSError as exc:
            return {"status": "error", "code": "gpu_query_unavailable", "gpus": [], "message": str(exc)}
        except Exception as exc:
            return {"status": "error", "code": "gpu_query_failed", "gpus": [], "message": str(exc)}

        gpus = []
        for parts in rows:
            parts = [p.strip() for p in parts]
            if not parts or not any(parts):
                continue
            if len(parts) >= 10:
                try:
                    index = int(parts[0])
                except (TypeError, ValueError):
                    continue

                def parse_int(value, default=None):
                    try:
                        return int(float(value.strip())) if value.strip().upper() != "N/A" and value.strip() else default
                    except (TypeError, ValueError):
                        return default

                p_draw = parse_int(parts[4], 0)
                p_lim = parse_int(parts[5], None)

                gpus.append({
                    "index": index,
                    "bus_id": parts[1].lower(),
                    "model": parts[2],
                    "temperature_c": parse_int(parts[3], None),
                    "power_draw_w": p_draw,
                    "power_limit_w": p_lim,
                    "total_memory_mb": parse_int(parts[6], None),
                    "used_memory_mb": parse_int(parts[7], None),
                    "free_memory_mb": parse_int(parts[8], None),
                    "mig_mode": parts[9]
                })
        if not gpus:
            return {
                "status": "empty",
                "code": "no_gpu_detected",
                "gpus": [],
                "message": "nvidia-smi returned no valid GPU records.",
            }
        return {"status": "success", "gpus": gpus}

    @staticmethod
    def get_defined_mdevs() -> dict:
        defined_map, _known = GPUInfoManager.get_defined_mdevs_status()
        return defined_map

    @staticmethod
    def get_defined_mdevs_status() -> tuple:
        """Return defined MDEVs and whether the mdevctl snapshot is reliable."""
        defined_map = {}
        try:
            res = run_cmd(["mdevctl", "list", "--defined"])
            if res.returncode != 0:
                return defined_map, False
            for line in res.stdout.split("\n"):
                if line.strip():
                    parts = line.split()
                    uuid = parts[0]
                    auto = "auto" in parts
                    defined_map[uuid] = {
                        "persistent": auto,
                        "parent_pci": parts[1] if len(parts) > 1 else None,
                        "type_id": parts[2] if len(parts) > 2 else None,
                    }
        except Exception:
            return defined_map, False
        return defined_map, True

    @staticmethod
    def find_sysfs_mdev_dir(bus_id: str, available_only: bool = True) -> str:
        # Search /sys/class/mdev_bus/ for matching SR-IOV VF PCI entries
        base_dir = "/sys/class/mdev_bus"
        try:
            if not os.path.exists(base_dir):
                return None
            entries = sorted(os.listdir(base_dir))
        except OSError:
            return None
        for entry in entries:
            if GPUInfoManager.match_pci(entry, bus_id):
                vf_dir = os.path.join(base_dir, entry)
                if available_only:
                    # Check if this VF has zero active mdevs
                    try:
                        mdev_entries = [d for d in os.listdir(vf_dir) if d.startswith("0000") or "-" in d]
                    except OSError:
                        continue
                    if len(mdev_entries) == 0:
                        return vf_dir
                else:
                    return vf_dir
        # Do not fall back to an occupied VF: create callers must never reuse
        # another MDEV's parent device.
        return None

    @staticmethod
    def get_mdev_vm_mapping() -> dict:
        mapping, _known = GPUInfoManager.get_mdev_vm_mapping_status()
        return mapping

    @staticmethod
    def get_mdev_vm_mapping_status() -> tuple:
        mapping = {}
        mapping_known = True
        # 1. Fast QEMU process cmdline scan
        try:
            res = run_cmd(["ps", "aux"])
            if res.returncode != 0:
                mapping_known = False
            for line in res.stdout.split("\n"):
                if "qemu" in line and "sysfsdev" in line:
                    vm_match = re.search(r"-name\s+(?:guest=)?([^\s,]+)", line)
                    vm_name = vm_match.group(1) if vm_match else "qemu-vm"
                    
                    uuid_matches = re.findall(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", line)
                    for u in uuid_matches:
                        mapping[u.lower()] = vm_name
        except Exception:
            mapping_known = False

        # 2. Virsh dumpxml fallback if available
        import shutil
        if shutil.which("virsh"):
            try:
                res_v = run_cmd(["virsh", "list", "--all", "--name"])
                if res_v.returncode != 0:
                    return mapping, False
                vms = [v.strip() for v in res_v.stdout.split("\n") if v.strip()]
                for vm in vms:
                    xml_res = run_cmd(["virsh", "dumpxml", vm])
                    if xml_res.returncode == 0:
                        uuids = re.findall(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", xml_res.stdout)
                        for u in uuids:
                            if u.lower() not in mapping:
                                mapping[u.lower()] = vm
                    else:
                        mapping_known = False
            except Exception:
                mapping_known = False

        return mapping, mapping_known

    @staticmethod
    def get_active_mdevs(bus_id: str) -> list:
        mdevs, _known = GPUInfoManager.get_active_mdevs_status(bus_id)
        return mdevs

    @staticmethod
    def get_active_mdevs_status(bus_id: str) -> tuple:
        """Return active MDEVs and whether the sysfs snapshot is complete."""
        mdevs = []
        snapshot_known = True
        base_dir = "/sys/class/mdev_bus"
        try:
            if not os.path.exists(base_dir):
                return mdevs, True
            entries = list(os.listdir(base_dir))
        except OSError:
            return mdevs, False

        defined_info, defined_known = GPUInfoManager.get_defined_mdevs_status()
        if not defined_known:
            snapshot_known = False
        vm_mapping, vm_mapping_known = GPUInfoManager.get_mdev_vm_mapping_status()

        for entry in entries:
            if GPUInfoManager.match_pci(entry, bus_id):
                vf_dir = os.path.join(base_dir, entry)
                try:
                    vf_entries = list(os.listdir(vf_dir))
                except OSError:
                    snapshot_known = False
                    continue
                for item in vf_entries:
                    mdev_path = os.path.join(vf_dir, item)
                    # UUID format check (hyphenated UUID string)
                    if len(item) == 36 and "-" in item:
                        type_name = "unknown"
                        type_id = "unknown"
                        type_dir = os.path.join(mdev_path, "mdev_type")
                        try:
                            if os.path.exists(type_dir):
                                name_file = os.path.join(type_dir, "name")
                                if os.path.exists(name_file):
                                    with open(name_file, 'r') as f:
                                        type_name = f.read().strip()
                                type_id = os.path.basename(os.path.realpath(type_dir))
                        except OSError:
                            # Keep the MDEV visible, but do not abort the GPU snapshot.
                            snapshot_known = False
                            type_name = "unknown"
                            type_id = "unknown"

                        defined = defined_info.get(item, {})
                        if type_id == "unknown" and defined.get("type_id"):
                            type_id = defined["type_id"]
                        if type_name == "unknown" and type_id != "unknown":
                            supported_name = os.path.join(
                                vf_dir, "mdev_supported_types", type_id, "name"
                            )
                            try:
                                if os.path.exists(supported_name):
                                    with open(supported_name, "r") as f:
                                        type_name = f.read().strip() or "unknown"
                            except OSError:
                                pass
                        
                        is_persistent = defined_info.get(item, {}).get("persistent", False)
                        used_by_vm = vm_mapping.get(item.lower(), None)
                        mdevs.append({
                            "uuid": item,
                            "parent_pci": entry,
                            "profile_name": type_name,
                            "type_id": type_id,
                            "sysfs_path": f"/sys/bus/mdev/devices/{item}",
                            "persistent": is_persistent,
                            "used_by_vm": used_by_vm,
                            "vm_mapping_known": vm_mapping_known,
                        })
        return mdevs, snapshot_known

    @staticmethod
    def get_mig_instances(bus_id: str) -> list:
        instances, _known = GPUInfoManager.get_mig_instances_status(bus_id)
        return instances

    @staticmethod
    def get_mig_instances_status(bus_id: str) -> tuple:
        """Return MIG GPU instances and whether the nvidia-smi snapshot is reliable."""
        gpu_node = GPUInfoManager.find_gpu(bus_id)
        if not gpu_node:
            return [], False

        smi_gpu_id = str(gpu_node["index"])
        mig_insts = []
        snapshot_known = True
        try:
            res = run_cmd(["nvidia-smi", "mig", "-lgi", "-i", smi_gpu_id])
            mig_query_output = f"{res.stdout}\n{res.stderr}".lower()
            no_mig_message = (
                "no mig-enabled devices found" in mig_query_output
                or "no gpu instances found" in mig_query_output
            )
            if no_mig_message:
                return [], True
            if res.returncode != 0:
                return [], False
            for line in res.stdout.split("\n"):
                line_str = line.strip()
                instance_marker = (
                    re.search(r"\bMIG\s+", line_str)
                    or re.search(r"\b\d+g\.\d+gb\b", line_str)
                )
                if not instance_marker:
                    continue

                # Standard nvidia-smi table: profile, profile ID, GI ID.
                match = re.search(
                    r"\bMIG\s+(?P<profile>\d+g\.\d+gb)\s+"
                    r"(?P<profile_id>\d+)\s+(?P<gi_id>\d+)\b",
                    line_str,
                )
                if not match:
                    snapshot_known = False
                    continue
                mig_insts.append({
                    "gpu_instance_id": int(match.group("gi_id")),
                    "compute_instance_id": None,
                    "mig_profile": match.group("profile"),
                })
        except (OSError, subprocess.SubprocessError):
            return [], False
        compute_instances, compute_state_known = GPUInfoManager.get_mig_compute_instances_status(bus_id)
        if not compute_state_known:
            return mig_insts, False
        compute_by_gi = {}
        for item in compute_instances:
            compute_by_gi.setdefault(item["gpu_instance_id"], []).append(item["compute_instance_id"])
        for item in mig_insts:
            ci_ids = compute_by_gi.get(item["gpu_instance_id"], [])
            item["compute_instance_id"] = ci_ids[0] if ci_ids else None
        return mig_insts, snapshot_known

    @staticmethod
    def get_mig_compute_instances(bus_id: str) -> list:
        """Return actual compute-instance IDs grouped by their GPU instance."""
        instances, _known = GPUInfoManager.get_mig_compute_instances_status(bus_id)
        return instances

    @staticmethod
    def get_mig_compute_instances_status(bus_id: str) -> tuple:
        """Return compute instances and whether the CI snapshot is reliable."""
        gpu_node = GPUInfoManager.find_gpu(bus_id)
        if not gpu_node:
            return [], False

        smi_gpu_id = str(gpu_node["index"])
        instances = []
        try:
            res = run_cmd(["nvidia-smi", "mig", "-lci", "-i", smi_gpu_id])
            if res.returncode != 0:
                return [], False
            for line in res.stdout.split("\n"):
                match = re.search(
                    r"\|\s*\d+\s+(\d+)\s+MIG\s+([\w\.]+)\s+\d+\s+(\d+)\s+",
                    line,
                )
                if match:
                    instances.append({
                        "gpu_instance_id": int(match.group(1)),
                        "mig_profile": match.group(2),
                        "compute_instance_id": int(match.group(3)),
                    })
        except (OSError, subprocess.SubprocessError):
            return [], False
        return instances, True

    @staticmethod
    def get_vgpu_mdev_mapping_status(bus_id: str = None) -> tuple:
        """Return NVIDIA's active MDEV-to-GI mapping and query completeness."""
        mapping = {}
        try:
            result = run_cmd(["nvidia-smi", "vgpu", "-q"])
            if result.returncode != 0:
                return mapping, False
            current_gpu = None
            current_uuid = None
            current_vm = None
            for line in result.stdout.splitlines():
                gpu_match = re.match(r"\s*GPU\s+([0-9A-Fa-f:.]+)\s*$", line)
                if gpu_match:
                    current_gpu = gpu_match.group(1).lower()
                    current_uuid = None
                    current_vm = None
                    continue

                if re.match(r"\s*vGPU ID\s*:", line):
                    current_uuid = None
                    current_vm = None
                    continue

                uuid_match = re.match(r"\s*MDEV UUID\s*:\s*(\S+)", line)
                if uuid_match:
                    current_uuid = uuid_match.group(1).lower()
                    continue

                vm_match = re.match(r"\s*VM Name\s*:\s*(.+?)\s*$", line)
                if vm_match:
                    current_vm = vm_match.group(1)
                    continue

                gi_match = re.match(r"\s*GPU Instance ID\s*:\s*(\S+)", line)
                if gi_match and current_uuid and gi_match.group(1).isdigit():
                    if bus_id is None or GPUInfoManager.match_pci(current_gpu, bus_id):
                        mapping[current_uuid] = {
                            "gpu_instance_id": int(gi_match.group(1)),
                            "bus_id": current_gpu,
                            "vm_name": current_vm,
                        }
        except (OSError, subprocess.SubprocessError):
            return {}, False
        return mapping, True
