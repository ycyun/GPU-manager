#compdef gpu-manager main.py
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
