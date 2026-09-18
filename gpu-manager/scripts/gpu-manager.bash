# gpu-manager Bash completion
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
