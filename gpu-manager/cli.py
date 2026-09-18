import argparse
import sys
import os
from formatters.text_formatter import TextFormatter
from formatters.json_formatter import JsonFormatter
from formatters.xml_formatter import XmlFormatter
from modules.gpu_info import GPUInfoManager
from modules.capacity import CapacityManager
from modules.mdev_manager import MDEVManager
from modules.mig_manager import MIGManager
from modules.doctor import DoctorManager
from modules import cmd_runner


# Try importing argcomplete for shell tab completion
try:
    import argcomplete
except ImportError:
    argcomplete = None

# Dynamic Completer for available profiles (only profiles with remaining_capacity > 0)
class ProfileCompleter:
    def __call__(self, prefix, parsed_args, **kwargs):
        gpu_id = getattr(parsed_args, "gpu", "all")
        gpus = GPUInfoManager.get_all_gpus()
        target_gpus = gpus
        if gpu_id and gpu_id != "all":
            found = GPUInfoManager.find_gpu(gpu_id)
            if found:
                target_gpus = [found]

        available_profiles = set()
        for g in target_gpus:
            profiles = get_runtime_capacity_profiles(g)
            for p in profiles:
                if p.get("remaining_capacity", 0) > 0:
                    available_profiles.add(p["profile_name"])

        return [p for p in sorted(available_profiles) if p.lower().startswith(prefix.lower())]

# Dynamic Completer for defined & active mdev UUIDs
class UUIDCompleter:
    def __call__(self, prefix, parsed_args, **kwargs):
        all_uuids = set()
        gpus = GPUInfoManager.get_all_gpus()
        for g in gpus:
            mdevs = GPUInfoManager.get_active_mdevs(g["bus_id"])
            for m in mdevs:
                all_uuids.add(m["uuid"])
        defined = GPUInfoManager.get_defined_mdevs()
        for u in defined.keys():
            all_uuids.add(u)
        return [u for u in sorted(all_uuids) if u.lower().startswith(prefix.lower())]


class GPUCompleter:
    def __call__(self, prefix, parsed_args, **kwargs):
        candidates = ["all"]
        for gpu in GPUInfoManager.get_all_gpus():
            candidates.extend([str(gpu["index"]), gpu["bus_id"]])
        return [value for value in sorted(set(candidates)) if value.lower().startswith(prefix.lower())]


class GIIDCompleter:
    def __call__(self, prefix, parsed_args, **kwargs):
        gpu_id = getattr(parsed_args, "gpu", "all")
        candidates = []
        gpus = GPUInfoManager.get_all_gpus()
        targets = gpus if gpu_id == "all" else [GPUInfoManager.find_gpu(gpu_id)]
        for gpu in targets:
            if gpu:
                candidates.extend(str(item["gpu_instance_id"])
                                  for item in GPUInfoManager.get_mig_instances(gpu["bus_id"]))
        return [value for value in sorted(set(candidates)) if value.startswith(prefix)]


def get_completion_values(kind: str, gpu_id: str = "all", profile_name: str = None) -> list:
    """Return one runtime completion candidate per line."""
    gpus = GPUInfoManager.get_all_gpus()
    if kind == "gpu":
        values = ["all"]
        for gpu in gpus:
            values.extend([str(gpu["index"]), gpu["bus_id"]])
        return sorted(set(values))

    if gpu_id and gpu_id != "all":
        target = GPUInfoManager.find_gpu(gpu_id)
        targets = [target] if target else []
    else:
        targets = gpus

    if kind == "profile":
        values = set()
        for gpu in targets:
            for item in get_runtime_capacity_profiles(gpu):
                if item.get("remaining_capacity", 0) > 0:
                    values.add(item["profile_name"])
        return sorted(values)

    if kind == "count":
        if len(targets) != 1 or not profile_name:
            return []
        profiles = get_runtime_capacity_profiles(targets[0])
        remaining = next((p["remaining_capacity"] for p in profiles
                          if p["profile_name"].lower() == profile_name.lower()), 0)
        return [str(value) for value in range(1, max(0, remaining) + 1)]

    if kind == "uuid":
        values = set()
        for gpu in targets:
            values.update(item["uuid"] for item in GPUInfoManager.get_active_mdevs(gpu["bus_id"]))
        if gpu_id == "all":
            values.update(GPUInfoManager.get_defined_mdevs().keys())
        return sorted(values)

    if kind == "gi-id":
        values = set()
        for gpu in targets:
            values.update(str(item["gpu_instance_id"])
                          for item in GPUInfoManager.get_mig_instances(gpu["bus_id"]))
        return sorted(values)

    return []


def get_runtime_mig_snapshot(gpu: dict, active_mdevs: list) -> tuple:
    """Return MIG state, MDEV-GI mapping state, and enriched MDEVs."""
    if gpu.get("mig_mode", "").lower() != "enabled":
        return [], True, True

    mig_instances, mig_state_known = GPUInfoManager.get_mig_instances_status(gpu["bus_id"])
    if not mig_state_known:
        return [], False, False

    mapping_known = True
    if active_mdevs:
        vgpu_map, mapping_known = GPUInfoManager.get_vgpu_mdev_mapping_status(gpu["bus_id"])
        if not mapping_known:
            return mig_instances, True, False
        for mdev in active_mdevs:
            mapped = vgpu_map.get(mdev["uuid"].lower())
            mdev["gpu_instance_id"] = (
                mapped.get("gpu_instance_id") if mapped else None
            )
    return mig_instances, True, mapping_known


def get_runtime_capacity_profiles(gpu: dict) -> list:
    """Return capacity candidates only from complete runtime host state."""
    profiles = CapacityManager.get_supported_profiles_from_sysfs(gpu["bus_id"])
    if not profiles:
        return []
    active, snapshot_known = GPUInfoManager.get_active_mdevs_status(gpu["bus_id"])
    if not snapshot_known:
        return []
    mig_instances, mig_state_known, mapping_known = get_runtime_mig_snapshot(gpu, active)
    if not mig_state_known or not mapping_known:
        return []
    return CapacityManager.calculate_remaining(
        gpu,
        active,
        profiles=profiles,
        mig_instances=mig_instances,
        mdev_mapping_known=mapping_known if gpu.get("mig_mode", "").lower() == "enabled" else None,
    )

def get_formatter(output_type: str):
    fmt = output_type.lower()
    if fmt == "json":
        return JsonFormatter(pretty=False)
    elif fmt == "json-pretty":
        return JsonFormatter(pretty=True)
    elif fmt == "xml":
        return XmlFormatter(pretty=False)
    elif fmt == "xml-pretty":
        return XmlFormatter(pretty=True)
    else:
        return TextFormatter()

def handle_status(args):
    gpu_id = getattr(args, "gpu", "all")
    gpu_result = GPUInfoManager.get_all_gpus_result()
    gpus = gpu_result["gpus"]
    target_gpus = []

    if gpu_result["status"] != "success":
        data = {
            "status": "error",
            "code": gpu_result.get("code"),
            "message": gpu_result.get("message", "GPU query failed."),
        }
        formatter = get_formatter(args.output)
        print(formatter.format_status(data))
        return data

    if gpu_id == "all":
        target_gpus = gpus
    else:
        norm_target = str(gpu_id).strip().lower()
        for g in gpus:
            if (
                str(g["index"]) == norm_target
                or GPUInfoManager.match_pci(g["bus_id"], norm_target)
            ):
                target_gpus.append(g)
                break

    if not target_gpus:
        data = {"status": "error", "message": f"GPU '{gpu_id}' not found."}
    else:
        gpu_nodes = []
        warnings = []
        for g in target_gpus:
            mdevs, mdev_state_known = GPUInfoManager.get_active_mdevs_status(g["bus_id"])
            migs, mig_state_known = GPUInfoManager.get_mig_instances_status(g["bus_id"])
            node = dict(g)
            node["mdev_devices"] = mdevs
            node["mdev_state_known"] = mdev_state_known
            node["mig_instances"] = migs
            node["mig_state_known"] = mig_state_known
            if g.get("mig_mode", "").lower() == "enabled":
                vgpu_map, vgpu_mapping_known = GPUInfoManager.get_vgpu_mdev_mapping_status(g["bus_id"])
                node["vgpu_mapping_known"] = vgpu_mapping_known
                for mdev in mdevs:
                    mapped = vgpu_map.get(mdev["uuid"].lower())
                    if mapped:
                        mdev["gpu_instance_id"] = mapped.get("gpu_instance_id")
                        mdev["vgpu_vm_name"] = mapped.get("vm_name")
                if not vgpu_mapping_known and mdevs:
                    warnings.append(
                        f"GPU {g['bus_id']} vGPU-to-GI mapping is unavailable; targeted GI operations may be blocked."
                    )
            else:
                node["vgpu_mapping_known"] = True

            for mdev in mdevs:
                if not mdev.get("vm_mapping_known", True):
                    mdev["usage_state"] = "unknown"
                elif mdev.get("used_by_vm"):
                    mdev["usage_state"] = "in_use"
                else:
                    mdev["usage_state"] = "free"
            usage_counts = {"free": 0, "in_use": 0, "unknown": 0}
            for mdev in mdevs:
                usage_counts[mdev["usage_state"]] += 1
            node["mdev_usage_summary"] = usage_counts
            node["safe_for_mdev_delete"] = (
                mdev_state_known
                and all(mdev["usage_state"] == "free" for mdev in mdevs)
            )
            node["safe_for_mig_targeted_delete"] = (
                mig_state_known
                and (
                    g.get("mig_mode", "").lower() != "enabled"
                    or node.get("vgpu_mapping_known", False)
                )
            )
            if not mdev_state_known:
                warnings.append(
                    f"GPU {g['bus_id']} MDEV state is incomplete; destructive operations are blocked."
                )
            if not mig_state_known:
                warnings.append(
                    f"GPU {g['bus_id']} MIG state is unavailable; destructive operations are blocked."
                )
            gpu_nodes.append(node)
        data = {"status": "success", "gpu_nodes": gpu_nodes}
        if warnings:
            data["warnings"] = warnings

    formatter = get_formatter(args.output)
    print(formatter.format_status(data))
    return data

def handle_profiles(args):
    gpu_id = getattr(args, "gpu", "all")
    gpu_result = GPUInfoManager.get_all_gpus_result()
    gpus = gpu_result["gpus"]
    target_gpus = []

    if gpu_result["status"] != "success":
        data = {
            "status": "error",
            "code": gpu_result.get("code"),
            "message": gpu_result.get("message", "GPU query failed."),
        }
        formatter = get_formatter(args.output)
        print(formatter.format_profiles(data))
        return data

    if gpu_id == "all":
        target_gpus = gpus
    else:
        norm_target = str(gpu_id).strip().lower()
        for g in gpus:
            if (
                str(g["index"]) == norm_target
                or GPUInfoManager.match_pci(g["bus_id"], norm_target)
            ):
                target_gpus.append(g)
                break

    if not target_gpus:
        data = {"status": "error", "message": f"GPU '{gpu_id}' not found."}
    else:
        gpu_nodes = []
        warnings = []
        for g in target_gpus:
            mdevs, mdev_state_known = GPUInfoManager.get_active_mdevs_status(g["bus_id"])
            runtime_profiles = CapacityManager.get_supported_profiles_from_sysfs(g["bus_id"])
            migs, mig_state_known, mapping_known = get_runtime_mig_snapshot(g, mdevs)
            profiles = (
                CapacityManager.calculate_remaining(
                    g,
                    mdevs,
                    profiles=runtime_profiles,
                    mig_instances=migs,
                    mdev_mapping_known=(
                        mapping_known if g.get("mig_mode", "").lower() == "enabled" else None
                    ),
                )
                if mdev_state_known and mig_state_known and mapping_known and runtime_profiles else []
            )
            node = dict(g)
            node["mdev_state_known"] = mdev_state_known
            node["mig_state_known"] = mig_state_known
            node["mdev_gi_mapping_known"] = mapping_known
            node["supported_profiles"] = profiles
            if not mdev_state_known:
                warnings.append(
                    f"GPU {g['bus_id']} MDEV state is incomplete; capacity is unavailable."
                )
            if not mig_state_known:
                warnings.append(
                    f"GPU {g['bus_id']} MIG state is unavailable; capacity is unavailable."
                )
            if not mapping_known:
                warnings.append(
                    f"GPU {g['bus_id']} MDEV-to-GI mapping is unavailable; capacity is unavailable."
                )
            gpu_nodes.append(node)
        data = {"status": "success", "gpu_nodes": gpu_nodes}
        if warnings:
            data["warnings"] = warnings

    formatter = get_formatter(args.output)
    print(formatter.format_profiles(data))
    return data

def check_preflight_warnings():
    try:
        report = DoctorManager.check_all()
        fails = [c for c in report["checks"] if c["status"] == "FAIL"]
        warns = [c for c in report["checks"] if c["status"] == "WARN"]
        if fails or warns:
            sys.stderr.write("[WARNING] Host virtualization environment has unconfigured items:\n")
            for item in fails + warns:
                sys.stderr.write(f"  - [{item['status']}] {item['name']}: {item['details']}\n")
            sys.stderr.write("  Run 'gpu-manager doctor --fix' or 'gpu-manager check --fix' to resolve.\n\n")
    except Exception:
        pass

def handle_doctor(args):
    formatter = get_formatter(args.output)
    if getattr(args, "fix", False):
        res = DoctorManager.fix_all(
            dry_run=getattr(args, "dry_run", False),
            yes=getattr(args, "yes", False),
        )
    else:
        res = DoctorManager.check_all()

    if hasattr(formatter, "format_doctor"):
        print(formatter.format_doctor(res))
    else:
        print(formatter.format_action_result(res))
    return res

def handle_set(args):
    check_preflight_warnings()
    formatter = get_formatter(args.output)
    mode_flags = [name for name, enabled in (
        ("mig", args.mig), ("vgpu", args.vgpu), ("passthrough", args.passthrough)
    ) if enabled]
    if args.mode and mode_flags:
        res = {"status": "error", "message": "A positional mode cannot be combined with --mig, --vgpu, or --passthrough."}
    elif len(mode_flags) > 1:
        res = {"status": "error", "message": "Specify only one of --mig, --vgpu, or --passthrough."}
    else:
        mode = args.mode or (mode_flags[0] if mode_flags else None)
        if not mode:
            res = {"status": "error", "message": "Mode parameter is required. Specify 'mig', 'vgpu', or 'passthrough'."}
        else:
            res = MIGManager.set_gpu_mode(gpu_identifier=args.gpu, mode=mode, reset=not args.no_reset)
    print(formatter.format_action_result(res))
    return res

def handle_get(args):
    return handle_status(args)

def handle_create(args):
    check_preflight_warnings()
    formatter = get_formatter(args.output)

    is_persistent = not getattr(args, "non_persistent", False)
    count = getattr(args, "count", 1)
    if count < 1:
        res = {"status": "error", "message": "Count must be at least 1."}
        print(formatter.format_action_result(res))
        return res
    if count > 1 and args.uuid:
        res = {"status": "error", "message": "--uuid cannot be combined with --count greater than 1."}
        print(formatter.format_action_result(res))
        return res

    remaining = MDEVManager.get_remaining_capacity(args.gpu, args.profile)
    if remaining is not None and count > remaining:
        res = {
            "status": "error",
            "code": "capacity_exceeded",
            "requested_count": count,
            "remaining_capacity": remaining,
            "message": (
                f"Requested {count} mdev device(s), but only {remaining} "
                f"instance(s) of profile '{args.profile}' remain on GPU {args.gpu}."
            ),
        }
        print(formatter.format_action_result(res))
        return res

    created_items = []
    for _ in range(count):
        item = MDEVManager.create_mdev(
            gpu_identifier=args.gpu,
            profile_name=args.profile,
            custom_uuid=args.uuid if count == 1 else None,
            persistent=is_persistent
        )
        if item.get("status") != "success":
            res = {
                "status": "partial_failure" if created_items else "error",
                "created_items": created_items,
                "error": item,
                "message": f"Created {len(created_items)} of {count} requested mdev device(s)."
            }
            print(formatter.format_action_result(res))
            return res
        created_items.append(item)

    res = created_items[0] if count == 1 else {
        "status": "success",
        "command": "mdev_create",
        "requested_count": count,
        "created_items": created_items,
        "message": f"Successfully created {count} mdev device(s) on GPU {args.gpu}."
    }
    print(formatter.format_action_result(res))
    return res

def handle_delete(args):
    formatter = get_formatter(args.output)
    if args.uuid:
        res = MDEVManager.delete_mdev(mdev_uuid=args.uuid)
    elif args.all:
        gpu_id = args.gpu if args.gpu else "all"
        res = MDEVManager.delete_all(gpu_identifier=gpu_id)
    else:
        res = {"status": "error", "message": "Specify --uuid <UUID> or --all [--gpu <GPU_ID>] to delete."}
    print(formatter.format_action_result(res))
    return res

def handle_reset(args):
    formatter = get_formatter(args.output)
    if args.all and args.gpu:
        res = {"status": "error", "message": "--all cannot be combined with --gpu."}
        print(formatter.format_action_result(res))
        return res
    gpu_id = args.gpu if args.gpu else "all"
    res = MDEVManager.delete_all(gpu_identifier=gpu_id)
    print(formatter.format_action_result(res))
    return res

def handle_mig(args):
    formatter = get_formatter(args.output)
    if args.mig_action == "enable":
        res = MIGManager.set_mig_mode(args.gpu, enable=True, reset=not args.no_reset)
    elif args.mig_action == "disable":
        res = MIGManager.set_mig_mode(args.gpu, enable=False, reset=not args.no_reset)
    elif args.mig_action == "create":
        is_persistent = not getattr(args, "non_persistent", False)
        res = MIGManager.create_mig_onestop(
            args.gpu,
            profile_name=args.profile,
            count=args.count,
            persistent=is_persistent,
            raw_mig_only=getattr(args, "raw_mig_only", False)
        )
    elif args.mig_action == "destroy":
        res = MIGManager.destroy_mig(args.gpu, gi_id=args.gi_id, destroy_all=args.all)
    else:
        res = {"status": "error", "message": "Unknown MIG action."}
    print(formatter.format_action_result(res))
    return res

def handle_vgpu(args):
    formatter = get_formatter(args.output)
    if args.vgpu_action == "create":
        is_persistent = not getattr(args, "non_persistent", False)
        res = MDEVManager.create_mdev(
            gpu_identifier=args.gpu,
            profile_name=args.profile,
            custom_uuid=args.uuid,
            persistent=is_persistent
        )
    elif args.vgpu_action == "delete":
        res = MDEVManager.delete_mdev(mdev_uuid=args.uuid)
    else:
        res = {"status": "error", "message": "Unknown vgpu action."}

    print(formatter.format_action_result(res))
    return res

def handle_mdev(args):
    formatter = get_formatter(args.output)
    if args.mdev_action == "create":
        is_persistent = not getattr(args, "non_persistent", False)
        res = MDEVManager.create_mdev(
            gpu_identifier=args.gpu,
            profile_name=args.profile,
            custom_uuid=args.uuid,
            persistent=is_persistent
        )
    elif args.mdev_action == "delete":
        res = MDEVManager.delete_mdev(mdev_uuid=args.uuid)
    else:
        res = {"status": "error", "message": "Unknown mdev action."}

    print(formatter.format_action_result(res))
    return res

def handle_completion_legacy(args):
    sh = (args.shell or "bash").lower()
    script_name = "gpu-manager"
    if sh == "bash":
        print(f"""# gpu-manager Bash completion
_gpu_manager_completions() {{
    local cur prev words cword
    _init_completion || return

    local commands="set get create delete reset status profiles mig vgpu mdev completion"
    if [[ ${{cword}} -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "${{commands}}" -- "${{cur}}") )
        return 0
    fi

    case "${{words[1]}}" in
        set)
            if [[ "${{prev}}" == "--gpu" ]]; then
                COMPREPLY=( $(compgen -W "0 1 all" -- "${{cur}}") )
            else
                COMPREPLY=( $(compgen -W "mig vgpu passthrough --gpu --mig --vgpu --passthrough" -- "${{cur}}") )
            fi
            ;;
        get|status|profiles)
            if [[ "${{prev}}" == "--gpu" ]]; then
                COMPREPLY=( $(compgen -W "0 1 all" -- "${{cur}}") )
            else
                COMPREPLY=( $(compgen -W "--gpu --output -o -d" -- "${{cur}}") )
            fi
            ;;
        create)
            if [[ "${{prev}}" == "--gpu" ]]; then
                COMPREPLY=( $(compgen -W "0 1" -- "${{cur}}") )
            elif [[ "${{prev}}" == "--profile" ]]; then
                local profs=$(gpu-manager profiles -o json 2>/dev/null | grep -o '"profile_name": "[^"]*"' | cut -d'"' -f4 | sort -u)
                COMPREPLY=( $(compgen -W "${{profs}}" -- "${{cur}}") )
            else
                COMPREPLY=( $(compgen -W "--gpu --profile --count --uuid --persistent --non-persistent" -- "${{cur}}") )
            fi
            ;;
        delete)
            if [[ "${{prev}}" == "--uuid" ]]; then
                local uuids=$(gpu-manager status -o json 2>/dev/null | grep -o '"uuid": "[^"]*"' | cut -d'"' -f4)
                COMPREPLY=( $(compgen -W "${{uuids}}" -- "${{cur}}") )
            elif [[ "${{prev}}" == "--gpu" ]]; then
                COMPREPLY=( $(compgen -W "0 1 all" -- "${{cur}}") )
            else
                COMPREPLY=( $(compgen -W "--uuid --gpu --all" -- "${{cur}}") )
            fi
            ;;
        reset)
            if [[ "${{prev}}" == "--gpu" ]]; then
                COMPREPLY=( $(compgen -W "0 1 all" -- "${{cur}}") )
            else
                COMPREPLY=( $(compgen -W "--gpu --all" -- "${{cur}}") )
            fi
            ;;
    esac
}}
complete -F _gpu_manager_completions gpu-manager main.py
""")
    elif sh == "zsh":
        print(f"""#compdef gpu-manager main.py

_gpu_manager() {{
    local -a commands
    commands=(
        'set:Configure GPU mode (mig, vgpu, passthrough)'
        'get:Get GPU status and readiness'
        'create:Create vGPU or MIG mdev instance'
        'delete:Delete mdev instance or GPU resources'
        'reset:Reset GPU resources'
        'status:Show GPU status'
        'profiles:List GPU profiles and capacity'
        'completion:Generate shell autocompletion script'
    )
    _describe -t commands 'gpu-manager command' commands
}}
_gpu_manager "$@"
""")

def handle_completion(args):
    sh = (args.shell or "bash").lower()
    if sh == "bash":
        print("""# gpu-manager Bash completion
_gpu_manager_completions() {
    local cur prev words cword gpu profile candidate
    _init_completion || return
    local commands="set get create delete reset doctor check status profiles mig vgpu mdev completion"
    local options="--gpu --profile --count --uuid --gi-id --all --output -o --debug -d --verbose -v --persistent --non-persistent --no-reset --raw-mig-only --fix --dry-run --yes"
    local i kind=""
    gpu="all"; profile=""
    for ((i=1; i<cword; i++)); do
        [[ "${words[i]}" == "--gpu" ]] && gpu="${words[i+1]}"
        [[ "${words[i]}" == "--profile" ]] && profile="${words[i+1]}"
    done
    if [[ ${cword} -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "${commands}" -- "${cur}") )
        return 0
    fi
    case "${prev}" in
        --gpu) kind="gpu"; gpu="all" ;;
        --profile) kind="profile" ;;
        --count) kind="count" ;;
        --uuid) kind="uuid" ;;
        --gi-id) kind="gi-id" ;;
    esac
    if [[ -n "$kind" ]]; then
        COMPREPLY=()
        if [[ -n "$profile" ]]; then
            while IFS= read -r candidate; do
                [[ -n "$candidate" && "$candidate" == "$cur"* ]] && COMPREPLY+=("$candidate")
            done < <(gpu-manager completion-values --kind "$kind" --gpu "$gpu" --profile "$profile" 2>/dev/null)
        else
            while IFS= read -r candidate; do
                [[ -n "$candidate" && "$candidate" == "$cur"* ]] && COMPREPLY+=("$candidate")
            done < <(gpu-manager completion-values --kind "$kind" --gpu "$gpu" 2>/dev/null)
        fi
        return 0
    fi
    case "${words[1]}" in
        set) COMPREPLY=( $(compgen -W "mig vgpu passthrough $options" -- "${cur}") ) ;;
        mig|vgpu|mdev) COMPREPLY=( $(compgen -W "enable disable create destroy delete $options" -- "${cur}") ) ;;
        *) COMPREPLY=( $(compgen -W "$options" -- "${cur}") ) ;;
    esac
}
complete -F _gpu_manager_completions gpu-manager main.py
""")
    elif sh == "zsh":
        print("""#compdef gpu-manager main.py
_gpu_manager() {
    local -a commands candidates
    local gpu profile kind
    commands=(
        'set:Configure GPU mode (mig, vgpu, passthrough)'
        'get:Get GPU status and readiness'
        'create:Create vGPU or MIG mdev instance'
        'delete:Delete mdev instance or GPU resources'
        'reset:Reset GPU resources'
        'doctor:Check host virtualization prerequisites'
        'check:Check host virtualization prerequisites'
        'status:Show GPU status'
        'profiles:List GPU profiles and capacity'
        'mig:Manage MIG instances'
        'vgpu:Manage Standard vGPU devices'
        'mdev:Manage mediated devices'
        'completion:Generate shell autocompletion script'
    )
    if (( CURRENT == 2 )); then
        _describe -t commands 'gpu-manager command' commands
        return
    fi
    gpu=all; profile=''
    local i
    for (( i=2; i<CURRENT; i++ )); do
        [[ "${words[i]}" == '--gpu' ]] && gpu="${words[i+1]}"
        [[ "${words[i]}" == '--profile' ]] && profile="${words[i+1]}"
    done
    case "${words[CURRENT-1]}" in
        --gpu) kind=gpu ;;
        --profile) kind=profile ;;
        --count) kind=count ;;
        --uuid) kind=uuid ;;
        --gi-id) kind=gi-id ;;
        *) kind='' ;;
    esac
    if [[ -n "$kind" ]]; then
        if [[ "$kind" == count ]]; then
            candidates=("${(@f)$(gpu-manager completion-values --kind count --gpu "$gpu" --profile "$profile" 2>/dev/null)}")
        else
            candidates=("${(@f)$(gpu-manager completion-values --kind "$kind" --gpu "$gpu" 2>/dev/null)}")
        fi
        _describe -t "$kind" "$kind" candidates
        return
    fi
    _values 'options' '--gpu[Target GPU]' '--profile[Profile]' '--count[Count]' '--uuid[UUID]' '--gi-id[GI ID]' '--all[All]' '--output[Output format]' '--persistent[Persistent]' '--non-persistent[Non-persistent]' '--no-reset[Skip reset]' '--raw-mig-only[Hardware MIG only]' '--fix[Apply host fixes]' '--dry-run[Preview host fixes]' '--yes[Approve host fixes]'
}
compdef _gpu_manager gpu-manager main.py
""")

def handle_completion_values(args):
    for value in get_completion_values(args.kind, args.gpu, args.profile):
        print(value)
    return {"status": "success"}

def main(argv=None):
    parent_parser = argparse.ArgumentParser(add_help=False)
    parent_parser.add_argument("-o", "--output", choices=["text", "json", "json-pretty", "xml", "xml-pretty"], default="text", help="Output format")
    parent_parser.add_argument("-d", "--debug", action="store_true", help="Enable debug/verbose command logging")
    parent_parser.add_argument("-v", "--verbose", action="store_true", help="Enable debug/verbose command logging")

    parser = argparse.ArgumentParser(prog="gpu-manager", description="NVIDIA A100 GPU KVM Manager", parents=[parent_parser])
    subparsers = parser.add_subparsers(dest="command", help="Sub-commands")

    # 1. set
    p_set = subparsers.add_parser("set", help="Configure GPU mode (mig, vgpu, passthrough)", parents=[parent_parser])
    p_set.add_argument("--gpu", required=True, help="Target GPU Index or PCI Bus ID")
    p_set.add_argument("mode", nargs="?", choices=["mig", "vgpu", "passthrough"], help="GPU mode: mig, vgpu, or passthrough")
    mode_flags = p_set.add_mutually_exclusive_group()
    mode_flags.add_argument("--mig", action="store_true", help="Enable MIG mode")
    mode_flags.add_argument("--vgpu", action="store_true", help="Enable Standard vGPU mode")
    mode_flags.add_argument("--passthrough", action="store_true", help="Enable Direct Passthrough mode")
    p_set.add_argument("--no-reset", action="store_true", help="Skip GPU reset")

    # 2. get
    p_get = subparsers.add_parser("get", help="Get GPU status and readiness report", parents=[parent_parser])
    p_get.add_argument("--gpu", default="all", help="Target GPU Index or PCI Bus ID")
    p_get.add_argument("--all", action="store_true", help="Show all GPUs")

    def add_persistence_options(command_parser):
        persistence = command_parser.add_mutually_exclusive_group()
        persistence.add_argument("--persistent", action="store_true", dest="persistent", help="Enable mdevctl --auto (default)")
        persistence.add_argument("--non-persistent", action="store_true", dest="non_persistent", help="Disable mdevctl --auto")
        command_parser.set_defaults(persistent=True, non_persistent=False)

    # 3. create
    p_create = subparsers.add_parser("create", help="Create vGPU or MIG mdev instance", parents=[parent_parser])
    p_create.add_argument("--gpu", required=True, help="Target GPU")
    p_crt_prof = p_create.add_argument("--profile", required=True, help="Profile name")
    p_crt_uuid = p_create.add_argument("--uuid", help="Custom UUID")
    p_create.add_argument("--count", type=int, default=1, help="Count")
    add_persistence_options(p_create)

    # 4. delete
    p_delete = subparsers.add_parser("delete", help="Delete mdev instance or GPU resources", parents=[parent_parser])
    delete_target = p_delete.add_mutually_exclusive_group()
    p_del_uuid = delete_target.add_argument("--uuid", help="mdev UUID to delete")
    p_delete.add_argument("--gpu", help="Target GPU identifier for --all")
    delete_target.add_argument("--all", action="store_true", help="Delete all instances")

    # 5. reset
    p_reset = subparsers.add_parser("reset", help="Reset GPU resources", parents=[parent_parser])
    p_reset.add_argument("--gpu", help="Target GPU identifier")
    p_reset.add_argument("--all", action="store_true", help="Reset all GPUs")

    # 6. completion
    p_completion = subparsers.add_parser("completion", help="Generate shell autocompletion script", parents=[parent_parser])
    p_completion.add_argument("shell", nargs="?", choices=["bash", "zsh"], default="bash", help="Target shell")

    p_completion_values = subparsers.add_parser("completion-values", help=argparse.SUPPRESS, parents=[parent_parser])
    p_completion_values.add_argument("--kind", required=True, choices=["gpu", "profile", "count", "uuid", "gi-id"])
    p_completion_values.add_argument("--gpu", default="all")
    p_completion_values.add_argument("--profile")

    # 7. doctor / check
    p_doctor = subparsers.add_parser("doctor", help="Check host virtualization prerequisites & auto-fix", parents=[parent_parser])
    p_doctor.add_argument("--fix", action="store_true", help="Automatically fix missing host virtualization prerequisites")
    p_doctor.add_argument("--dry-run", action="store_true", help="Show remediation actions without changing the host")
    p_doctor.add_argument("--yes", action="store_true", help="Approve host changes requested by --fix")

    p_check = subparsers.add_parser("check", help="Check host virtualization prerequisites & auto-fix", parents=[parent_parser])
    p_check.add_argument("--fix", action="store_true", help="Automatically fix missing host virtualization prerequisites")
    p_check.add_argument("--dry-run", action="store_true", help="Show remediation actions without changing the host")
    p_check.add_argument("--yes", action="store_true", help="Approve host changes requested by --fix")


    # Legacy Commands (Backward Compatible)
    p_status = subparsers.add_parser("status", help="Show GPU status", parents=[parent_parser])
    p_status.add_argument("--gpu", default="all", help="Target GPU Index or PCI Bus ID")

    p_profiles = subparsers.add_parser("profiles", help="List profiles and remaining capacity", parents=[parent_parser])
    p_profiles.add_argument("--gpu", default="all", help="Target GPU Index or PCI Bus ID")

    p_mig = subparsers.add_parser("mig", help="Manage MIG instances", parents=[parent_parser])
    mig_sub = p_mig.add_subparsers(dest="mig_action")
    
    p_mig_en = mig_sub.add_parser("enable", help="Enable MIG mode", parents=[parent_parser])
    p_mig_en.add_argument("--gpu", required=True, help="Target GPU")
    p_mig_en.add_argument("--no-reset", action="store_true", help="Skip GPU reset")

    p_mig_dis = mig_sub.add_parser("disable", help="Disable MIG mode", parents=[parent_parser])
    p_mig_dis.add_argument("--gpu", required=True, help="Target GPU")
    p_mig_dis.add_argument("--no-reset", action="store_true", help="Skip GPU reset")

    p_mig_crt = mig_sub.add_parser("create", help="One-stop create MIG and vGPU mdev", parents=[parent_parser])
    p_mig_crt.add_argument("--gpu", required=True, help="Target GPU")
    p_mig_crt.add_argument("--profile", required=True, help="MIG profile (e.g. 3g.20gb)")
    p_mig_crt.add_argument("--count", type=int, default=1, help="Count of instances")
    add_persistence_options(p_mig_crt)
    p_mig_crt.add_argument("--raw-mig-only", action="store_true", help="Create MIG hardware instance only")

    p_mig_dst = mig_sub.add_parser("destroy", help="Destroy MIG instances", parents=[parent_parser])
    p_mig_dst.add_argument("--gpu", required=True, help="Target GPU")
    mig_destroy_target = p_mig_dst.add_mutually_exclusive_group(required=True)
    mig_destroy_target.add_argument("--gi-id", type=int, help="Target GI ID")
    mig_destroy_target.add_argument("--all", action="store_true", help="Destroy all MIG instances")

    p_vgpu = subparsers.add_parser("vgpu", help="Manage Standard vGPU devices (MIG Disabled)", parents=[parent_parser])
    vgpu_sub = p_vgpu.add_subparsers(dest="vgpu_action")

    p_vgpu_crt = vgpu_sub.add_parser("create", help="Create Standard vGPU mdev", parents=[parent_parser])
    p_vgpu_crt.add_argument("--gpu", required=True, help="Target GPU")
    p_vgpu_crt.add_argument("--profile", required=True, help="vGPU profile")
    p_vgpu_crt.add_argument("--uuid", help="Custom UUID")
    add_persistence_options(p_vgpu_crt)

    p_vgpu_del = vgpu_sub.add_parser("delete", help="Delete Standard vGPU mdev", parents=[parent_parser])
    p_vgpu_del.add_argument("--uuid", required=True, help="mdev UUID to delete")

    p_mdev = subparsers.add_parser("mdev", help="Manage Universal mdev devices", parents=[parent_parser])
    mdev_sub = p_mdev.add_subparsers(dest="mdev_action")

    p_mdev_crt = mdev_sub.add_parser("create", help="Create Universal mdev", parents=[parent_parser])
    p_mdev_crt.add_argument("--gpu", required=True, help="Target GPU")
    p_mdev_crt.add_argument("--profile", required=True, help="Profile name or type_id")
    p_mdev_crt.add_argument("--uuid", help="Custom UUID")
    add_persistence_options(p_mdev_crt)

    p_mdev_del = mdev_sub.add_parser("delete", help="Delete mdev", parents=[parent_parser])
    p_mdev_del.add_argument("--uuid", required=True, help="mdev UUID to delete")

    # Bind Completers for argcomplete if available
    if argcomplete:
        gpu_completer = GPUCompleter()
        profile_completer = ProfileCompleter()
        uuid_completer = UUIDCompleter()
        gi_id_completer = GIIDCompleter()
        for gpu_arg in [
            p_set, p_get, p_create, p_delete, p_reset, p_status, p_profiles,
            p_mig_en, p_mig_dis, p_mig_crt, p_mig_dst, p_vgpu_crt, p_mdev_crt
        ]:
            for action in getattr(gpu_arg, "_actions", []):
                if action.dest == "gpu":
                    action.completer = gpu_completer
        for profile_arg in [p_create, p_mig_crt, p_vgpu_crt, p_mdev_crt]:
            for action in profile_arg._actions:
                if action.dest == "profile":
                    action.completer = profile_completer
        for uuid_arg in [p_delete, p_vgpu_del, p_mdev_del]:
            for action in uuid_arg._actions:
                if action.dest == "uuid":
                    action.completer = uuid_completer
        for action in p_mig_dst._actions:
            if action.dest == "gi_id":
                action.completer = gi_id_completer
        p_crt_prof.completer = ProfileCompleter()
        p_del_uuid.completer = UUIDCompleter()
        argcomplete.autocomplete(parser)

    args = parser.parse_args(argv)

    if args.debug or args.verbose:
        cmd_runner.DEBUG_MODE = True

    result = None
    if args.command == "set":
        result = handle_set(args)
    elif args.command == "get":
        result = handle_get(args)
    elif args.command == "create":
        result = handle_create(args)
    elif args.command == "delete":
        result = handle_delete(args)
    elif args.command == "reset":
        result = handle_reset(args)
    elif args.command in ["doctor", "check"]:
        result = handle_doctor(args)
    elif args.command == "completion":
        handle_completion(args)
        return 0
    elif args.command == "completion-values":
        result = handle_completion_values(args)

    elif args.command == "status":
        result = handle_status(args)
    elif args.command == "profiles":
        result = handle_profiles(args)
    elif args.command == "mig":
        result = handle_mig(args)
    elif args.command == "vgpu":
        result = handle_vgpu(args)
    elif args.command == "mdev":
        result = handle_mdev(args)
    else:
        parser.print_help()
        return 0

    return 0 if not isinstance(result, dict) or result.get("status") == "success" else 1

if __name__ == "__main__":
    sys.exit(main())
