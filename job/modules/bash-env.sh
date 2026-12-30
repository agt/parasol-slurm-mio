# Each bash script reads this at its start, because BASH_ENV names it, in the shell and in the jobs. It gives them "module" and "ml", which
# scripts from other clusters call, and "conda" where the image has only micromamba. The work is done in module.sh, in a process of its own.
# Nothing else may change here for the script, and all of it has to work under "bash -eu", too. It is always at /tmp/slurm/modules:
# node-entry.sh puts it there in the pods of jobs, and shell.sh in the shell. So what a job gets from the shell also fits there.

if [[ ${BASH_ENV:-} == /tmp/slurm/modules/bash-env.sh ]]; then
    __parasol_next=${PARASOL_BASH_ENV:-}
else                                        # shell.sh has called this. What the image itself wants to be read has been read already
    __parasol_next=""
    export PARASOL_BASH_ENV=${BASH_ENV:-} BASH_ENV=/tmp/slurm/modules/bash-env.sh
fi
# For "source activate", and for scripts of a /bin/sh that does not read BASH_ENV. At the end, so that it hides nothing
[[ :${PATH:-}: == *:/tmp/slurm/modules/bin:* ]] || export PATH=${PATH:-/usr/bin:/bin}:/tmp/slurm/modules/bin

# Not if there is one already: it is this one, from the shell that started the script, or a real one. All are exported, because
# an interactive shell does not read BASH_ENV
if ! declare -F module > /dev/null; then
    module() { __parasol_module module "$@"; }
    ml() { __parasol_module ml "$@"; }
    __parasol_module() {
        local __parasol_code="" __parasol_rc=0
        __parasol_code=$(/bin/bash -p /tmp/slurm/modules/module.sh "$@" < /dev/null) || __parasol_rc=$?
        eval "$__parasol_code"
        return "$__parasol_rc"
    }
    export -f module ml __parasol_module
fi

# "conda activate" is a function of conda, which a script has only after "conda init" or conda.sh. With a real conda, get it from there.
# Without one, micromamba does the same for most commands
if ! declare -F conda > /dev/null && { type -P conda || type -P micromamba; } > /dev/null; then
    conda() {
        if type -P conda > /dev/null; then
            [[ ${1:-} == @(activate|deactivate) ]] || { command conda "$@"; return; }
            unset -f conda
            eval "$(command conda shell.bash hook)"
            conda "$@"
            return
        fi
        local root=${MAMBA_ROOT_PREFIX:-$HOME/micromamba} word words=()
        export MAMBA_ROOT_PREFIX=$root                      # its hook does not work with "set -u" otherwise
        case ${1:-} in
            activate|deactivate)
                declare -F micromamba > /dev/null || eval "$(command micromamba shell hook -s bash)"
                # An environment that was made with the conda of another image
                if [[ $1 == activate && -n ${2:-} && $2 != */* && ! -d $root/envs/$2 && -d $HOME/.conda/envs/$2 ]]; then
                    micromamba activate "$HOME/.conda/envs/$2"
                else
                    micromamba "$@"
                fi ;;
            shell.*)    echo : ;;                           # eval "$(conda shell.bash hook)": this function is there already
            init)       echo "conda: note: nothing to do. \"conda activate\" works here, with micromamba" >&2 ;;
            info)       if [[ ${2:-} == --base ]]; then echo "$root"; else command micromamba "$@"; fi ;;
            run)        for word in "$@"; do [[ $word == @(--no-capture-output|--live-stream) ]] || words+=("$word"); done
                        command micromamba "${words[@]}" ;;
            *)          command micromamba "$@" ;;
        esac
    }
    export -f conda
    if ! type -P mamba > /dev/null && ! declare -F mamba > /dev/null; then
        mamba() { conda "$@"; }
        export -f mamba
    fi
fi

[[ $__parasol_next != *[\$\`]* ]] || eval "__parasol_next=\"$__parasol_next\""      # bash does so with BASH_ENV
[[ ! -r $__parasol_next || $__parasol_next == /tmp/slurm/modules/bash-env.sh ]] || . "$__parasol_next" || :
unset __parasol_next
