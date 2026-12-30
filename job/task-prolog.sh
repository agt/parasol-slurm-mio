#!/bin/bash -p
# Slurm's TaskProlog: what it prints changes the environment of the job's script.
#
# As with any Slurm, a job gets the environment of the shell that it was typed
# in. So a conda or venv environment that is active there is active in the job:
# the home directory is the same, and so is the image, if the job names no other.
# Three things are different here:
# - what describes the machine comes from the job's pod;
# - when the job has another image than the shell, that image's PATH and the like
#   count, and not those of the shell;
# - with --export=NAME only the named variables have come, and the pod fills in
#   the rest. PARASOL_IMAGE, which every pod sets, tells whether all have come.

# The addresses of the job's nodes, from slurmctld, which has them from their registration
if [[ -e /tmp/slurm/hosts && ! -e /tmp/slurm/hosts.all ]]; then
    source "$(dirname "$0")/common.sh"
    find_slurm                              # Slurm gives this program another PATH than the job's
    timeout 5 scontrol -o show node "$SLURM_JOB_NODELIST" 2>/dev/null |
        sed -nE 's/^NodeName=(\S+) .* NodeAddr=([0-9.]+) .*/\2 \1/p' > /tmp/slurm/hosts.$$
    [[ -s /tmp/slurm/hosts.$$ ]] && mv /tmp/slurm/hosts.$$ /tmp/slurm/hosts
    touch /tmp/slurm/hosts.all
fi
[[ ${PARASOL_IN_JOB:-} != "$SLURM_JOB_ID" ]] || exit 0      # a step of the job's script: leave alone what the script set. Another number has come from the job that submitted this one
echo "export PARASOL_IN_JOB=$SLURM_JOB_ID"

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

# IMPORT_TINI_ENV is from "launch.sh -H": a login shell would take the PATH of this pod's first process, which has no Slurm
for v in SLURM_SACK_SOCKET SLURM_JWT SLURM_CONTAINER SLURM_GET_USER_ENV SSH_AUTH_SOCK XDG_RUNTIME_DIR DISPLAY KUBECONFIG KRB5CCNAME IMPORT_TINI_ENV; do echo "unset $v"; done
echo "export SLURM_CONF=/tmp/slurm/conf/slurm.conf"                     # the shell has another
[[ -z ${SLURM_EXPORT_ENV:-} ]] || echo "export SLURM_EXPORT_ENV=ALL"    # or every srun in the script would start with a nearly empty environment

is_machine() { [[ $1 == @(KUBERNETES_*|NSS_WRAPPER_*|LD_PRELOAD|HOSTNAME|NVIDIA_*|CUDA_*) ]]; }
declare -A given=() pod=()
while IFS= read -r -d '' pair; do given[${pair%%=*}]=1; done < /proc/$$/environ
while IFS= read -r -d '' pair; do
    v=${pair%%=*} x=${pair#*=}
    [[ $x == *$'\n'* || $v == *[^A-Za-z0-9_]* || $v == @(SLURM_CONF|PWD|OLDPWD|SHLVL|_|PARASOL_IN_JOB|SLURM_MIO_*|NSS_WRAPPER_HOSTS) ]] || pod[$v]=$x
done < /tmp/slurm/pod.env
if [[ -z ${PARASOL_IMAGE:-} ]]; then all="" same=""; else all=1; [[ $PARASOL_IMAGE == "${pod[PARASOL_IMAGE]}" ]] && same=1 || same=""; fi
if [[ -n $all ]]; then
    for v in "${!given[@]}"; do is_machine "$v" && [[ $v != @(CUDA_VISIBLE_DEVICES|NSS_WRAPPER_HOSTS) && -z ${pod[$v]+set} ]] && echo "unset $v"; done
fi
for v in "${!pod[@]}"; do
    # What has not come at all; and if all of the shell's has come, what is wrong for this pod. CUDA_VISIBLE_DEVICES is from Slurm, if it is there
    if [[ -z ${given[$v]:-} ]] || { [[ -n $all && $v != CUDA_VISIBLE_DEVICES ]] && { [[ -z $same ]] || is_machine "$v"; }; }; then
        echo "export $v=${pod[$v]}"
    fi
done
[[ -z $all && -n ${given[TMPDIR]:-} ]] || echo "export TMPDIR=/tmp"
echo "export PARASOL_IMAGE=${pod[PARASOL_IMAGE]}"
exit 0
