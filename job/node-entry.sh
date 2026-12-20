#!/bin/bash -p
# One pod of a job: one Slurm node, named like the pod's host (<gang>-<index>),
# as large as DSMLP_SLURM_NODE says. The broker made the pod (head/dsmlp_slurm/pods.py).
here=$(cd "$(dirname "$0")" && pwd)
ls "$DSMLP_SLURM_DATA" > /dev/null          # or NFS goes on saying for a while that a new file does not exist
source "$here/common.sh"
me=$(hostname)
gang=${me%-*}

find_slurm || { log "this image has no Slurm: no slurmd in /opt/k8s-support/slurm, /opt/slurm or the PATH"; echo "The image has no Slurm" > /dev/termination-log; exit 1; }

command -v kubectl > /dev/null && PATH=$here/bin:$PATH      # sbatch in a job: the head reads its options, as on the login node

# A slurmd that is newer than the head never registers, and Slurm only says "Insane message length"
theirs=$("$SLURM_PREFIX/sbin/slurmd" -V | grep -o '[0-9.]*$') ours=$(grep -o '[0-9.]*$' "$DATA/version")
if [[ -n $theirs && -n $ours && $(printf '%s\n' "${theirs%.*}" "${ours%.*}" | sort -V | tail -n 1) != "${ours%.*}" ]]; then
    why="Slurm $theirs in this image is newer than the $ours of your Slurm's head, which cannot work"
    log "$why"; echo "$why" > /dev/termination-log; exit 1
fi

mkdir -p /tmp/slurm/spool
echo "$SLURM_PREFIX" > /tmp/slurm/prefix    # for the prolog and the epilog, which have a small environment
mkdir -p -m 700 /tmp/slurm/conf
cp "$DATA/slurm.key" "$DATA/cgroup.conf" /tmp/slurm/conf/ && chmod 600 /tmp/slurm/conf/slurm.key || exit 1
{
    cat "$DATA/slurm.conf"
    echo "MessageTimeout=60"                 # so that squeue or scancel in a job wait for a new head, which takes about ten seconds
    [[ -d $SLURM_PREFIX/lib/slurm ]] && echo "PluginDir=$SLURM_PREFIX/lib/slurm"    # where it is here, not where it was built to be
    # With the names of the gang as ordinary nodes, srun in the job asks DNS and the hosts file for addresses, and never the head
    # The GPUs belong there too, or slurmd drops them as "more than expected in slurm.conf"
    echo "NodeName=$gang-[0-$(( DSMLP_SLURM_PODS - 1 ))] CPUs=1 $(grep -o 'Gres=[^ ]*' <<< "$DSMLP_SLURM_NODE")"
} > "$SLURM_CONF"
SLURM_HEAD=$(sed -n 's/^SlurmctldHost=.*(\(.*\))$/\1/p' "$SLURM_CONF")

# The GPUs that Kubernetes gave to this pod. Without AutoDetect=off slurmd finds all of the machine's, also in a pod that has none.
echo "AutoDetect=off" > /tmp/slurm/conf/gres.conf
if (( DSMLP_SLURM_GPUS > 0 )); then
    for device in /dev/nvidia[0-9]*; do
        [[ -c $device ]] && echo "Name=gpu ${DSMLP_SLURM_GPU_TYPE:+Type=$DSMLP_SLURM_GPU_TYPE }File=$device"
    done >> /tmp/slurm/conf/gres.conf
    found=$(grep -c '^Name=gpu' /tmp/slurm/conf/gres.conf)
    (( found == DSMLP_SLURM_GPUS )) || log "asked for $DSMLP_SLURM_GPUS GPUs, and the pod shows $found: $(ls /dev/nvidia* 2>&1 | tr '\n' ' ')"
fi

# The addresses of the gang's nodes; task-prolog.sh adds the others'. DNS may lag, and one name that does not resolve blocks the whole job.
echo "$(hostname -i | awk '{print $1}') $me" > /tmp/slurm/hosts
export NSS_WRAPPER_HOSTS=/tmp/slurm/hosts
env -0 > /tmp/slurm/pod.env                 # what the job's script starts with, for task-prolog.sh

run() {                                     # with default signals, or Ctrl-C would be dead in every job
    env --default-signal=INT,QUIT "$SLURM_PREFIX/sbin/slurmd" -d "$SLURM_PREFIX/sbin/slurmstepd" -Z -D -b -N "$me" --conf "$DSMLP_SLURM_NODE" >> "$DATA/log/slurmd.$me.log" 2>&1 &
    slurmd=$!
}
steps() { pgrep -f '^slurmstepd: ' > /dev/null; }
# PrologFlags=Contain adds a step "extern", which stays when slurmctld has forgotten the job
job_steps() { pgrep -f '^slurmstepd: \[[0-9]+\.([0-9]|batch|interactive)' > /dev/null; }

# TERM from Kubernetes: stay until the last step is gone, then leave at once, so as not to hold a GPU for the rest of the grace period.
# The broker sees that the pod is ending and tells Slurm, so that the tasks on all pods get TERM, and KillWait seconds.
trap 'ending=1; log "TERM from Kubernetes"' TERM
log "slurmd for job $DSMLP_SLURM_JOB: $DSMLP_SLURM_NODE"
run
ending="" alone="" away=0 silent=0 unknown=0 ticks=0 since_term=0
while kill -0 $slurmd 2>/dev/null; do
    sleep 0.5 & wait $!
    if [[ -n $ending ]]; then
        since_term=$(( since_term + 1 ))
        steps || { log "no step left, leaving"; trap '' TERM; kill -TERM $slurmd; wait $slurmd; exit 143; }
        # Without a head nobody else can warn the tasks: TERM now, KILL after ten seconds
        (( since_term == 4 )) && ! head_answers && { alone=1; log "no head: TERM to the tasks here"; for s in $(pgrep -f '^slurmstepd: '); do pkill -TERM -P "$s"; done; }
        [[ -n $alone ]] && (( since_term == 24 )) && for s in $(pgrep -f '^slurmstepd: '); do pkill -KILL -P "$s"; done
        [[ -n $alone ]] && (( since_term == 30 )) && { log "leaving without a word to Slurm"; trap '' TERM; pkill -KILL -f '^slurmstepd: '; kill -TERM $slurmd; exit 143; }
        continue
    fi
    ticks=$(( ticks + 1 ))
    (( ticks % 10 == 0 )) || continue       # the rest every 5 seconds
    if ! head_answers; then
        away=$(( away + 1 )) silent=$(( silent + 1 ))
        if (( away * 5 >= 600 )) && ! job_steps; then
            log "no head for $(( away * 5 )) s, and nothing runs here: leaving"
            kill -TERM $slurmd; wait $slurmd; exit 1
        fi
        (( silent >= 4 )) && { silent=0; log "no head for 20 s: starting one"; "$here/dsmlp-slurm" start 2>&1 | tail -2 | while read -r line; do log "$line"; done; }
        continue
    fi
    silent=0 away=0
    # A slurmctld that was killed within seconds of our registration has forgotten this node, and slurmd never registers again by itself
    if ! job_steps && [[ $(timeout 5 scontrol show node "$me" 2>&1) == *"not found"* ]]; then
        unknown=$(( unknown + 1 ))
        (( unknown >= 2 )) && { unknown=0; log "Slurm does not know $me: registering again"; kill -TERM $slurmd; wait $slurmd; run; }
    else
        unknown=0
    fi
done
wait $slurmd; rc=$?
why="slurmd ended by itself with $rc: $(tail -n 2 "$DATA/log/slurmd.$me.log")"
log "$why"
echo "$why" > /dev/termination-log             # the broker shows it to the user
exit 1
