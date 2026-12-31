#!/bin/bash -p
# Slurm's TaskEpilog. It runs when the job's script has ended, before that is
# reported. First it tells the head what the job has used, and its steps, so that sacct has it as
# soon as the job has ended. Then: are all pods of the job still there? mpirun returns 0 when it loses
# one, and a ruined run would count as completed. Here the node goes down first.
[[ -z ${SLURM_STEP_ID:-} ]] || exit 0       # srun's own steps notice by themselves
source "$(dirname "$0")/common.sh"
{ tell_use; tell_steps; } > /dev/null 2>&1
[[ ${SLURM_NNODES:-1} -gt 1 && -n ${SLURM_JOB_NODELIST:-} ]] || exit 0
find_slurm                                  # Slurm gives this program another PATH than the job's
dead=()
while read -r address node; do               # by address: a name that DNS does not know is not a dead pod
    timeout 3 bash -pc ": < /dev/tcp/$address/6818" 2>/dev/null < /dev/null || dead+=("$node")
done < /tmp/slurm/hosts
(( ${#dead[@]} )) || exit 0
echo "$(date -u +%T) job $SLURM_JOB_ID: pods gone at the end of the script: ${dead[*]}"
sleep 4                                     # the broker knows why a pod died and ends the job with a message; this process is killed then
for _ in {1..60}; do
    scontrol update nodename="$(IFS=,; echo "${dead[*]}")" state=down reason="pod gone at the end of the script" && break
    sleep 2
done
sleep 60
