import os
import subprocess
import shutil
from modules.cmd_runner import run_cmd
from modules.package_manager import PackageManager

SRIOV_SERVICE_CONTENT = """[Unit]
Description=Enable NVIDIA GPU SR-IOV Virtual Functions at Boot
After=network.target nvidia-vgpud.service nvidia-vgpu-mgr.service
Before=mdevctl.service

[Service]
Type=oneshot
ExecStart=/usr/lib/nvidia/sriov-manage -e all
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""

PERSISTENCED_SERVICE_CONTENT = """[Unit]
Description=NVIDIA Persistence Mode Enable Service Fallback
After=network.target

[Service]
Type=oneshot
ExecStart=/usr/bin/nvidia-smi -pm 1
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""

class DoctorManager:
    @staticmethod
    def _write_managed_file(path: str, content: str, action: str) -> dict:
        """Write a managed config only after preserving an existing version."""
        backup_path = None
        try:
            if os.path.exists(path):
                with open(path, "r") as f:
                    current = f.read()
                if current == content:
                    return {
                        "action": action,
                        "status": "success",
                        "file": path,
                        "unchanged": True,
                    }

                backup_path = f"{path}.gpu-manager.bak"
                if not os.path.exists(backup_path):
                    shutil.copy2(path, backup_path)

            with open(path, "w") as f:
                f.write(content)
            result = {"action": action, "status": "success", "file": path}
            if backup_path:
                result["backup_file"] = backup_path
            return result
        except Exception as exc:
            result = {
                "action": action,
                "status": "error",
                "file": path,
                "message": str(exc),
            }
            if backup_path:
                result["backup_file"] = backup_path
            return result

    @staticmethod
    def _fix_command(action: str, command: list) -> dict:
        result = run_cmd(command)
        return {
            "action": action,
            "status": "success" if result.returncode == 0 else "error",
            "command": command,
            "return_code": result.returncode,
            "message": (result.stdout or result.stderr or "").strip(),
        }

    @staticmethod
    def check_iommu() -> dict:
        cmdline_path = "/proc/cmdline"
        if os.path.exists(cmdline_path):
            with open(cmdline_path, "r") as f:
                content = f.read()
            if "intel_iommu=on" in content or "amd_iommu=on" in content or "iommu=pt" in content:
                return {"status": "OK", "name": "IOMMU Virtualization", "details": "Intel VT-d / AMD IOMMU kernel option is enabled."}
        return {"status": "WARN", "name": "IOMMU Virtualization", "details": "IOMMU option not detected in /proc/cmdline. Ensure intel_iommu=on or amd_iommu=on in GRUB."}

    @staticmethod
    def check_vgpu_driver() -> dict:
        try:
            res = run_cmd(["nvidia-smi"])
            if res.returncode == 0 and os.path.exists("/sys/class/mdev_bus"):
                return {"status": "OK", "name": "NVIDIA GRID vGPU Driver", "details": "NVIDIA vGPU Manager Host Driver is running and sysfs mdev_bus is available."}
            elif res.returncode == 0:
                return {"status": "WARN", "name": "NVIDIA GRID vGPU Driver", "details": "nvidia-smi working, but /sys/class/mdev_bus not found. Verify GRID vGPU Host driver is installed instead of desktop driver."}
        except Exception as e:
            pass
        return {"status": "FAIL", "name": "NVIDIA GRID vGPU Driver", "details": "nvidia-smi command failed or NVIDIA driver not loaded."}

    @staticmethod
    def check_mdevctl() -> dict:
        if shutil.which("mdevctl"):
            manager = PackageManager.detect()
            result = {"status": "OK", "name": "mdevctl Package", "details": "mdevctl tool is installed."}
            if manager:
                result["package_manager"] = manager.describe()
            return result

        manager = PackageManager.detect()
        result = {
            "status": "FAIL",
            "name": "mdevctl Package",
            "details": "mdevctl tool is not found.",
            "package_manager": manager.describe() if manager else None,
        }
        if manager and manager.can_install:
            result["fix_command"] = [manager.executable, "install", "-y", "mdevctl"]
        else:
            result["details"] += " No supported repository package manager was detected."
        return result

    @staticmethod
    def check_persistenced() -> dict:
        try:
            res = run_cmd(["systemctl", "is-active", "nvidia-persistenced"])
            if res.stdout and res.stdout.strip() == "active":
                return {"status": "OK", "name": "NVIDIA Persistence Daemon", "details": "nvidia-persistenced daemon service is active."}
            
            # Check nvidia-smi persistence mode if daemon not active
            res_pm = run_cmd(["nvidia-smi", "--query-gpu=persistence_mode", "--format=csv,noheader"])
            if res_pm.stdout and "Enabled" in res_pm.stdout:
                return {"status": "OK", "name": "NVIDIA Persistence Mode", "details": "Persistence Mode is Enabled via nvidia-smi -pm 1 (Fallback service active)."}
        except Exception:
            pass
        return {"status": "WARN", "name": "NVIDIA Persistence Daemon", "details": "nvidia-persistenced or Persistence Mode is inactive. Run 'gpu-manager doctor --fix' to create fallback service."}


    @staticmethod
    def check_vfio_module() -> dict:
        try:
            res = run_cmd(["lsmod"])
            if res.stdout and "nvidia_vgpu_vfio" in res.stdout:
                return {"status": "OK", "name": "NVIDIA VFIO Kernel Module", "details": "nvidia_vgpu_vfio kernel module is loaded."}
        except Exception:
            pass
        return {"status": "WARN", "name": "NVIDIA VFIO Kernel Module", "details": "nvidia_vgpu_vfio module not loaded. Run 'modprobe nvidia-vgpu-vfio'."}

    @staticmethod
    def check_vfio_conf() -> dict:
        conf_path = "/etc/modules-load.d/nvidia-vgpu-vfio.conf"
        if os.path.exists(conf_path):
            with open(conf_path, "r") as f:
                content = f.read()
            if "nvidia-vgpu-vfio" in content:
                return {"status": "OK", "name": "VFIO Auto-load Conf", "details": f"{conf_path} configured."}
        return {"status": "WARN", "name": "VFIO Auto-load Conf", "details": f"{conf_path} missing or incomplete."}

    @staticmethod
    def check_vgpu_services() -> dict:
        try:
            res_d = run_cmd(["systemctl", "is-active", "nvidia-vgpud"])
            res_mgr = run_cmd(["systemctl", "is-active", "nvidia-vgpu-mgr"])
            d_active = res_d.stdout and res_d.stdout.strip() == "active"
            mgr_active = res_mgr.stdout and res_mgr.stdout.strip() == "active"
            if mgr_active or d_active:
                act_svc = "nvidia-vgpu-mgr" if mgr_active else "nvidia-vgpud"
                return {"status": "OK", "name": "vGPU Daemon Services", "details": f"vGPU Manager service ({act_svc}) is active."}
            return {"status": "WARN", "name": "vGPU Daemon Services", "details": f"nvidia-vgpud ({res_d.stdout.strip() if res_d.stdout else 'N/A'}), nvidia-vgpu-mgr ({res_mgr.stdout.strip() if res_mgr.stdout else 'N/A'}) inactive or missing."}
        except Exception:
            return {"status": "WARN", "name": "vGPU Daemon Services", "details": "nvidia-vgpud / nvidia-vgpu-mgr systemd services not found."}

    @staticmethod
    def check_sriov_service() -> dict:
        service_path = "/etc/systemd/system/nvidia-sriov.service"
        sriov_tool = "/usr/lib/nvidia/sriov-manage"
        if not os.path.exists(sriov_tool):
            return {
                "status": "FAIL",
                "name": "NVIDIA SR-IOV Manager",
                "details": f"{sriov_tool} does not exist; SR-IOV VFs cannot be enabled by the configured service.",
                "path": sriov_tool,
            }
        if os.path.exists(service_path):
            try:
                res = run_cmd(["systemctl", "is-enabled", "nvidia-sriov.service"])
                if res.stdout and res.stdout.strip() in ["enabled", "linked"]:
                    return {"status": "OK", "name": "NVIDIA SR-IOV Boot Service", "details": f"{service_path} exists and enabled."}
            except Exception:
                pass
            return {"status": "WARN", "name": "NVIDIA SR-IOV Boot Service", "details": f"{service_path} exists but not enabled."}
        return {
            "status": "WARN",
            "name": "NVIDIA SR-IOV Boot Service",
            "details": f"{service_path} does not exist.",
            "path": service_path,
            "sriov_tool": sriov_tool,
        }


    @staticmethod
    def check_all() -> dict:
        checks = [
            DoctorManager.check_iommu(),
            DoctorManager.check_vgpu_driver(),
            DoctorManager.check_mdevctl(),
            DoctorManager.check_persistenced(),
            DoctorManager.check_vfio_module(),
            DoctorManager.check_vfio_conf(),
            DoctorManager.check_vgpu_services(),
            DoctorManager.check_sriov_service()
        ]
        has_fail = any(c["status"] == "FAIL" for c in checks)
        has_warn = any(c["status"] == "WARN" for c in checks)
        overall = "FAIL" if has_fail else ("WARN" if has_warn else "OK")

        return {
            "status": "success",
            "overall_health": overall,
            "checks": checks
        }


    @staticmethod
    def fix_all(dry_run: bool = False, yes: bool = False) -> dict:
        if dry_run:
            return {
                "status": "success",
                "dry_run": True,
                "message": "No host changes were made. The following remediation steps would be attempted.",
                "actions_taken": [
                    {"action": "install_mdevctl", "command": "package-manager install -y mdevctl"},
                    {"action": "enable_persistence", "command": "systemctl enable --now nvidia-persistenced"},
                    {"action": "enable_vfio", "command": "modprobe nvidia-vgpu-vfio"},
                    {"action": "enable_vgpu_services", "command": "systemctl enable --now nvidia-vgpud nvidia-vgpu-mgr"},
                    {"action": "enable_sriov_service", "file": "/etc/systemd/system/nvidia-sriov.service"},
                ],
            }
        if not yes:
            return {
                "status": "error",
                "code": "confirmation_required",
                "message": "doctor --fix changes host services and files; rerun with --yes or use --dry-run.",
            }
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            return {
                "status": "error",
                "code": "root_required",
                "message": "doctor --fix requires root privileges.",
            }

        fix_results = []

        # 1. mdevctl
        if not shutil.which("mdevctl"):
            manager = PackageManager.detect()
            if not manager:
                fix_results.append({
                    "action": "install_mdevctl",
                    "status": "error",
                    "message": "No supported package manager found (aspm, aspkg, dnf, yum, apt-get, rpm, or dpkg).",
                })
            else:
                install_result = manager.install("mdevctl")
                install_result["action"] = "install_mdevctl"
                fix_results.append(install_result)
                if install_result["status"] == "success":
                    fix_results.append({
                        "action": "verify_mdevctl",
                        "status": "success" if shutil.which("mdevctl") else "error",
                        "message": "mdevctl availability checked after installation.",
                    })

        # 2. nvidia-persistenced / fallback service
        res_pers = run_cmd(["systemctl", "enable", "--now", "nvidia-persistenced"])
        fix_results.append({
            "action": "enable_persistence",
            "status": "success" if res_pers.returncode == 0 else "error",
            "command": ["systemctl", "enable", "--now", "nvidia-persistenced"],
            "return_code": res_pers.returncode,
            "message": (res_pers.stdout or res_pers.stderr or "").strip(),
        })
        if res_pers.returncode != 0 or "not found" in (res_pers.stderr or "").lower():
            pers_service_path = "/etc/systemd/system/nvidia-persistenced.service"
            write_result = DoctorManager._write_managed_file(
                pers_service_path, PERSISTENCED_SERVICE_CONTENT, "write_persistence_fallback"
            )
            fix_results.append(write_result)
            if write_result["status"] == "success":
                fix_results.append(DoctorManager._fix_command("reload_systemd", ["systemctl", "daemon-reload"]))
                fix_results.append(DoctorManager._fix_command(
                    "enable_persistence_fallback",
                    ["systemctl", "enable", "--now", "nvidia-persistenced.service"],
                ))
        
        fix_results.append(DoctorManager._fix_command("enable_persistence_mode", ["nvidia-smi", "-pm", "1"]))


        # 3. nvidia-vgpu-vfio module & conf
        fix_results.append(DoctorManager._fix_command("load_vfio_module", ["modprobe", "nvidia-vgpu-vfio"]))
        conf_path = "/etc/modules-load.d/nvidia-vgpu-vfio.conf"
        os.makedirs(os.path.dirname(conf_path), exist_ok=True)
        fix_results.append(DoctorManager._write_managed_file(
            conf_path, "nvidia-vgpu-vfio\n", "write_vfio_module_config"
        ))

        # 4. vgpu daemons
        fix_results.append(DoctorManager._fix_command(
            "enable_vgpu_services",
            ["systemctl", "enable", "--now", "nvidia-vgpud", "nvidia-vgpu-mgr"],
        ))

        # 5. nvidia-sriov.service
        service_path = "/etc/systemd/system/nvidia-sriov.service"
        write_result = DoctorManager._write_managed_file(
            service_path, SRIOV_SERVICE_CONTENT, "write_sriov_service"
        )
        fix_results.append(write_result)
        if write_result["status"] == "success":
            fix_results.append(DoctorManager._fix_command("reload_systemd", ["systemctl", "daemon-reload"]))
            fix_results.append(DoctorManager._fix_command(
                "enable_sriov_service",
                ["systemctl", "enable", "--now", "nvidia-sriov.service"],
            ))

        recheck = DoctorManager.check_all()
        has_failures = any(
            isinstance(item, dict) and item.get("status") == "error"
            for item in fix_results
        )
        return {
            "status": "partial_failure" if has_failures else "success",
            "message": "Executed automatic fix routines for host virtualization prerequisites.",
            "actions_taken": fix_results,
            "overall_health": recheck["overall_health"],
            "checks": recheck["checks"]
        }
