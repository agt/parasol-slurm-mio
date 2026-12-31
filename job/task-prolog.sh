#!/bin/bash -p
# Slurm's TaskProlog: what it prints changes the environment of the job's script.
#
# As with any Slurm, a job gets the environment of the shell that it was typed
# in. So a conda or venv environment that is active there is active in the job:
# the home directory is the same, and so is the image, if the job names no other.
# Four things are different here:
# - what describes the machine comes from the job's pod;
# - when the job has another image than the shell, that image's PATH and the like
#   count, and not those of the shell;
# - with --export=NAME only the named variables have come, and the pod fills in
#   the rest. PARASOL_IMAGE, which every pod sets, tells whether all have come;
# - of --gpus=MODEL:2 and the like only the number is left.
# In a step without GPUs CUDA sees none.
# OMP_NUM_THREADS and three more are the number of CPUs, unless they are set: a pod
# shows all cores of its machine, and a program would start a thread for each of them.

[[ -e /tmp/slurm/used.before ]] || ( source "$(dirname "$0")/common.sh"; begin_use ) > /dev/null 2>&1         # from here on the job uses CPU time

# The addresses of the job's nodes, from slurmctld, which has them from their registration
if [[ -e /tmp/slurm/hosts && ! -e /tmp/slurm/hosts.all ]]; then
    source "$(dirname "$0")/common.sh"
    find_slurm                              # Slurm gives this program another PATH than the job's
    timeout 5 scontrol -o show node "$SLURM_JOB_NODELIST" 2>/dev/null |
        sed -nE 's/^NodeName=(\S+) .* NodeAddr=([0-9.]+) .*/\2 \1/p' > /tmp/slurm/hosts.$$
    [[ -s /tmp/slurm/hosts.$$ ]] && mv /tmp/slurm/hosts.$$ /tmp/slurm/hosts
    touch /tmp/slurm/hosts.all
fi
# From a step with --gres=none Slurm only takes CUDA_VISIBLE_DEVICES away, and then CUDA sees all GPUs of the pod. When it is empty CUDA sees none
no_gpus=""
[[ -n ${CUDA_VISIBLE_DEVICES+set} || $(< /tmp/slurm/conf/gres.conf) != *Name=gpu* ]] || { no_gpus=1; echo "export CUDA_VISIBLE_DEVICES="; }
# The CPUs of one task: what -c says, or an equal part of what the step has here. The job's script is one task, so without -c it has them all.
# PARASOL_THREADS tells our number from one that somebody has set: a step has fewer CPUs for each task than the script, and gets a number of its own.
# Python (os.process_cpu_count(), and so Pool(), from 3.13 on), Numba and TensorFlow do not go by OMP_NUM_THREADS. Not MKL_NUM_THREADS and the like as well:
# MKL, OpenBLAS and NumExpr do, and their own would go before what the user says there. Only whole numbers: with another PYTHON_CPU_COUNT Python does not start
threads() {                                 # with an argument: not those that the pod's image sets
    local v tasks=${SLURM_GTIDS//[^,]/} cpus=${SLURM_CPUS_PER_TASK:-}     # SLURM_GTIDS: the numbers of the tasks on this node, such as 0,1,2
    [[ $cpus == [1-9]*([0-9]) ]] || cpus=$(( ${SLURM_CPUS_ON_NODE:-0} / (${#tasks} + 1) ))
    [[ -n ${SLURM_CPUS_ON_NODE:-} ]] || return
    (( cpus > 0 )) || cpus=1
    for v in OMP_NUM_THREADS PYTHON_CPU_COUNT NUMBA_NUM_THREADS TF_NUM_INTRAOP_THREADS; do
        [[ -n ${1:-} && -n ${pod[$v]:-} ]] && continue
        [[ -n ${!v:-} && ${!v} != "${PARASOL_THREADS:-}" ]] || echo "export $v=$cpus"
    done
    echo "export PARASOL_THREADS=$cpus"
}
[[ ${PARASOL_IN_JOB:-} != "$SLURM_JOB_ID" ]] || { threads; exit 0; }      # a step of the job's script: leave alone what the script set. Another number has come from the job that submitted this one
echo "export PARASOL_IN_JOB=$SLURM_JOB_ID"

# With a hosts file nss_wrapper hides all other names from gethostbyname, which older programs use. So the job gets none, and waits here until
# DNS knows its pods: about two seconds after their start, and five more if somebody asked too early. It never asks for the name of a pod, but looks
# for the address in the Service of all pods. The cluster has several DNS servers, and one that is asked for a name too early says "no" for five seconds.
# If another one had the name already, the wait was over, and srun could still get that "no"
hosts=""
for (( i = 0; i < 40; i++ )); do
    missing="" known=""
    while read -r address node; do
        [[ $node != "${SLURMD_NODENAME:-}" ]] || continue                   # this pod knows itself
        known=${known:-$(env -u NSS_WRAPPER_HOSTS getent ahostsv4 "$SLURM_CLUSTER_NAME-nodes")}
        [[ $'\n'$known == *$'\n'"$address "* ]] || { missing=$node; break; }
    done < /tmp/slurm/hosts
    [[ -n $missing ]] || break
    sleep 0.5
done
[[ -z $missing ]] || { hosts=/tmp/slurm/hosts; echo "print DNS does not know the pod $missing. Names outside the job may not be found with gethostbyname"; }
[[ -n $hosts ]] && echo "export NSS_WRAPPER_HOSTS=$hosts" || echo "unset NSS_WRAPPER_HOSTS"

# IMPORT_TINI_ENV is from "launch.sh -H": a login shell would take the PATH of this pod's first process, which has no Slurm
for v in SLURM_SACK_SOCKET SLURM_JWT SLURM_CONTAINER SLURM_GET_USER_ENV SSH_AUTH_SOCK XDG_RUNTIME_DIR DISPLAY KUBECONFIG KRB5CCNAME IMPORT_TINI_ENV; do echo "unset $v"; done
# When a step of another job has called sbatch, what PMIx gave that step has come, too. A program with MPI would take it for its own and stop
[[ ${PMIX_NAMESPACE:-} != slurm.pmix.* || $PMIX_NAMESPACE == slurm.pmix."$SLURM_JOB_ID".* ]] || for v in ${!PMIX_*} SLURM_MPI_TYPE; do echo "unset $v"; done
echo "export SLURM_CONF=/tmp/slurm/conf/slurm.conf"                     # the shell has another
[[ -z ${SLURM_EXPORT_ENV:-} ]] || echo "export SLURM_EXPORT_ENV=ALL"    # or every srun in the script would start with a nearly empty environment
# Every srun in the script takes these for its own options. Slurm refuses a step that names a model in one place and not in another, such as with
# --gpus-per-task=1. The job has its model already, so here the number is enough. But when --gpus-per-task named the model, too, all fits together as it is
if [[ ${SLURM_TRES_PER_TASK:-} != *gres/gpu:* ]]; then
    for v in SLURM_GPUS SLURM_GPUS_PER_NODE SLURM_GPUS_PER_SOCKET; do
        case ${!v:-} in
            *,*) ;;                             # several models
            *:*) echo "export $v=${!v##*:}" ;;
            *[!0-9]*) echo "export $v=1" ;;     # a model alone
        esac
    done
fi

is_machine() { [[ $1 == @(KUBERNETES_*|NSS_WRAPPER_*|LD_PRELOAD|HOSTNAME|NVIDIA_*|CUDA_*) ]]; }
declare -A given=() pod=()
while IFS= read -r -d '' pair; do given[${pair%%=*}]=1; done < /proc/$$/environ
[[ -z $no_gpus ]] || given[CUDA_VISIBLE_DEVICES]=1          # as if it had come: the pod's own does not count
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
threads image
[[ -z $all && -n ${given[TMPDIR]:-} ]] || echo "export TMPDIR=/tmp"
echo "export PARASOL_IMAGE=${pod[PARASOL_IMAGE]}"
exit 0
