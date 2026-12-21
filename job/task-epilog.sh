#!/bin/bash -p
# Slurm's TaskEpilog. It runs when the job's script has ended, before that is
# reported: are all pods of the job still there? mpirun returns 0 when it loses
# one, and a ruined run would count as completed. Here the node goes down first.
[[ ${SLURM_NNODES:-1} -gt 1 && -n ${SLURM_JOB_NODELIST:-} && -z ${SLURM_STEP_ID:-} ]] || exit 0        # srun's own steps notice by themselves
source "$(dirname "$0")/common.sh"
find_slurm                                  # Slurm gives this program another PATH than the job's

# Does Slurm end the job already? Then its end is decided, and the pods that are
# left should go. Slurm sent its TERM to the script, before this program began,
# and its KILL comes only after KillWait. Without an answer, the job runs.
ending() {
    [[ $(timeout 5 scontrol -o show job "$SLURM_JOB_ID" 2>/dev/null) =~ JobState=([A-Z_]+) ]] &&
        [[ ${BASH_REMATCH[1]} =~ ^(COMPLETING|COMPLETED|CANCELLED|FAILED|TIMEOUT|NODE_FAIL|PREEMPTED|OUT_OF_MEMORY|BOOT_FAIL|DEADLINE|REQUEUED)$ ]]
}
# Wait so many seconds, or less if Slurm ends the job
wait_end() { local until=$((SECONDS + $1)); while (( SECONDS < until )); do ending && exit 0; sleep 1; done; }

ending && exit 0                            # Slurm ended the script: scancel, the time limit, a lost pod
dead=()
while read -r address node; do               # by address: a name that DNS does not know is not a dead pod
    timeout 3 bash -pc ": < /dev/tcp/$address/6818" 2>/dev/null < /dev/null || dead+=("$node")
done < "${SLURM_MIO_HOSTS:-/tmp/slurm/hosts}"
(( ${#dead[@]} )) || exit 0
echo "$(date -u +%T) job $SLURM_JOB_ID: pods gone at the end of the script: ${dead[*]}"
wait_end 4                                  # the broker knows why a pod died and ends the job with a message
for _ in {1..60}; do
    scontrol update nodename="$(IFS=,; echo "${dead[*]}")" state=down reason="pod gone at the end of the script" && break
    sleep 2
done
wait_end 60                                 # Slurm ends the job now, as a node of it is down
