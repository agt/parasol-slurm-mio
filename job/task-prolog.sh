#!/bin/bash -p
# Slurm's TaskProlog: what it prints changes the environment of the job's script.
# The machine's variables come from the pod, the user's from the submission, and
# what the submission lacks is filled in from the pod.

# The addresses of the job's nodes, from slurmctld, which has them from their registration
if [[ -e /tmp/slurm/hosts && ! -e /tmp/slurm/hosts.all ]]; then
    source "$(dirname "$0")/common.sh"
    find_slurm                              # Slurm gives this program another PATH than the job's
    timeout 5 scontrol -o show node "$SLURM_JOB_NODELIST" 2>/dev/null |
        sed -nE 's/^NodeName=(\S+) .* NodeAddr=([0-9.]+) .*/\2 \1/p' > /tmp/slurm/hosts.$$
    [[ -s /tmp/slurm/hosts.$$ ]] && mv /tmp/slurm/hosts.$$ /tmp/slurm/hosts
    touch /tmp/slurm/hosts.all
fi
[[ -z ${PARASOL_IN_JOB:-} ]] || exit 0        # a step of the job's script: leave alone what the script set
echo "export PARASOL_IN_JOB=1"

# With a hosts file nss_wrapper hides all other names from gethostbyname, which older programs use. So the job gets none, and waits here until
# DNS knows its pods: about two seconds after their start, and five more if somebody asked too early.
hosts=""
for (( i = 0; i < 40; i++ )); do
    missing=""
    while read -r _ node; do env -u NSS_WRAPPER_HOSTS getent ahostsv4 "$node" > /dev/null || { missing=$node; break; }; done < /tmp/slurm/hosts
    [[ -n $missing ]] || break
    sleep 0.5
done
[[ -z $missing ]] || { hosts=/tmp/slurm/hosts; echo "print DNS does not know the pod $missing. Names outside the job may not be found with gethostbyname"; }
[[ -n $hosts ]] && echo "export NSS_WRAPPER_HOSTS=$hosts" || echo "unset NSS_WRAPPER_HOSTS"

for v in SLURM_SACK_SOCKET SLURM_JWT SSH_AUTH_SOCK XDG_RUNTIME_DIR DISPLAY KUBECONFIG KRB5CCNAME; do echo "unset $v"; done
[[ -z ${SLURM_EXPORT_ENV:-} ]] || echo "export SLURM_EXPORT_ENV=ALL"    # or every srun in the script would start with a nearly empty environment

declare -A given=() named=()
while IFS= read -r -d '' pair; do given[${pair%%=*}]=1; done < /proc/$$/environ
# Variables from --export that would have disturbed sbatch itself (head/slurm_mio/submit.py)
for v in "${!given[@]}"; do
    [[ $v == PARASOL_SET_* ]] && { named[${v#PARASOL_SET_}]=1; echo "export ${v#PARASOL_SET_}=${!v}"; echo "unset $v"; }
done
while IFS= read -r -d '' pair; do
    v=${pair%%=*} x=${pair#*=}
    [[ $x == *$'\n'* || $v == *[^A-Za-z0-9_]* || -n ${named[$v]:-} ]] && continue
    case $v in
        SLURM_CONF|PWD|OLDPWD|SHLVL|_|PARASOL_*|SLURM_MIO_*|NSS_WRAPPER_HOSTS) ;;
        PATH|KUBERNETES_*|NSS_WRAPPER_*|LD_PRELOAD|LD_LIBRARY_PATH|HOSTNAME|HOME|USER|LOGNAME|SHELL|BASH_ENV|NVIDIA_*|CUDA_*)
            [[ $v == CUDA_VISIBLE_DEVICES && -n ${given[$v]:-} ]] || echo "export $v=$x" ;;          # the machine's
        *)  [[ -n ${given[$v]:-} ]] || echo "export $v=$x" ;;
    esac
done < /tmp/slurm/pod.env
[[ -n ${named[TMPDIR]:-} ]] || echo "export TMPDIR=/tmp"
exit 0
