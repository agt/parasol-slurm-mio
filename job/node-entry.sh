#!/bin/bash -p
# One pod of a job: one Slurm node, named like the pod's host (<gang>-<index>),
# as large as SLURM_MIO_NODE says. The broker made the pod (head/slurm_mio/pods.py).
here=$(cd "$(dirname "$0")" && pwd)
ls "$SLURM_MIO_DATA" > /dev/null          # or NFS goes on saying for a while that a new file does not exist
source "$here/common.sh"
gang=${me%-*}

find_slurm || { log "this image has no Slurm: no slurmd in ${SLURM_MIO_PREFIX:-/none}, /opt/k8s-support/slurm, /opt/slurm or the PATH"; echo "The image has no Slurm" > /dev/termination-log; exit 1; }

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
    echo "NodeName=$gang-[0-$(( SLURM_MIO_PODS - 1 ))] CPUs=1 $(grep -o 'Gres=[^ ]*' <<< "$SLURM_MIO_NODE")"
} > "$SLURM_CONF"
# For sacct alone (recipe/sacct): with the plugin that reads the record of the jobs. The same as in conf.py
{ cat "$SLURM_CONF"; echo "AccountingStorageType=accounting_storage/sqlite"; echo "AccountingStorageParameters=jobs=$DATA/jobs.db"; } > "${SLURM_CONF%/*}/sacct.conf"
# And for the step manager of a batch job: with the plugin that writes down the steps, as slurmctld has it (steps_conf in conf.py)
[[ -e $SLURM_PREFIX/lib/slurm/accounting_storage_steps.so ]] && { echo "AccountingStorageType=accounting_storage/steps"; echo "AccountingStorageParameters=steps=$STEPS"; } >> "$SLURM_CONF"
SLURM_HEAD=$(sed -n 's/^SlurmctldHost=.*(\(.*\))$/\1/p' "$SLURM_CONF")

# The GPUs that Kubernetes gave to this pod. Without AutoDetect=off slurmd finds all of the machine's, also in a pod that has none.
echo "AutoDetect=off" > /tmp/slurm/conf/gres.conf
if (( SLURM_MIO_GPUS > 0 )); then
    gpus=()
    for device in /dev/nvidia[0-9]*; do [[ -c $device ]] && gpus+=("File=$device"); done
    # Slices of one GPU (MIG) share its file, which Slurm takes only once. Then each slice is known by its UUID, which Slurm puts into CUDA_VISIBLE_DEVICES. The two files
    # are there because Slurm wants some; it does not use them. Only then: with a UUID PyTorch starts CUDA when it counts the GPUs, and programs that fork after it fail, such as some with vLLM
    if (( ${#gpus[@]} < SLURM_MIO_GPUS )); then
        mapfile -t slices < <(timeout 30 nvidia-smi -L 2>/dev/null | sed -n 's|.*UUID: \(MIG-[^)]*\)).*|MultipleFiles=/dev/nvidiactl,/dev/nvidia-uvm Flags=env_uuid UUID=\1|p')
        # Without the variable NCCL refuses to join slices of one GPU, and with it torchrun and the like. The job gets it through pod.env, below.
        # In a batch job of several pods the steps have only what the first pod says, so there the script has to set it. Not in every pod: then NCCL no longer says that two ranks took the same GPU by mistake
        (( ${#slices[@]} )) && gpus=("${slices[@]}") && export NCCL_MULTI_RANK_GPU_ENABLE=1
    fi
    (( ${#gpus[@]} )) && printf "Name=gpu ${SLURM_MIO_GPU_TYPE:+Type=$SLURM_MIO_GPU_TYPE }%s\n" "${gpus[@]}" >> /tmp/slurm/conf/gres.conf
    (( ${#gpus[@]} == SLURM_MIO_GPUS )) || log "asked for $SLURM_MIO_GPUS GPUs, and the pod shows ${#gpus[@]}: $(ls /dev/nvidia* 2>&1 | tr '\n' ' ')"
fi

# The addresses of the gang's nodes; task-prolog.sh adds the others'. DNS may lag, and one name that does not resolve blocks the whole job.
echo "$(getent ahostsv4 "$me" | awk '{print $1; exit}') $me" > /tmp/slurm/hosts
export NSS_WRAPPER_HOSTS=/tmp/slurm/hosts

# "module load" in the job's script (modules/). A copy, because each bash reads it, and the data directory is on NFS
cp -R "$here/modules" /tmp/slurm/modules && ln -s "$DATA/images" /tmp/slurm/modules/images && ln -s "$HOME/private/.slurm-mio-names" /tmp/slurm/modules/my-names
# What the job's script starts with, for task-prolog.sh. What the image names in BASH_ENV is read, too
env -0 PATH="$PATH:/tmp/slurm/modules/bin" PARASOL_BASH_ENV="${BASH_ENV:-}" BASH_ENV=/tmp/slurm/modules/bash-env.sh > /tmp/slurm/pod.env

# A shell lets its background processes ignore INT and QUIT, and all that they start: Ctrl-C would be dead in every job. Not so with job control
run() {
    set -m
    "$SLURM_PREFIX/sbin/slurmd" -d "$SLURM_PREFIX/sbin/slurmstepd" -Z -D -b -N "$me" --conf "$SLURM_MIO_NODE" >> "$DATA/log/slurmd.$me.log" 2>&1 &
    slurmd=$!
    set +m
}

# TERM from Kubernetes: stay until the last step is gone, then leave at once, so as not to hold a GPU for the rest of the grace period.
# The broker sees that the pod is ending and tells Slurm, so that the tasks on all pods get TERM, and KillWait seconds.
trap 'ending=1; log "TERM from Kubernetes"' TERM
log "slurmd for job $SLURM_MIO_JOB: $SLURM_MIO_NODE"
run
# What this image has: for "module" in this job, and for the hints in others
nice -n 19 /bin/bash -p /tmp/slurm/modules/probe.sh --keep > /dev/null 2>&1 < /dev/null &
ending="" alone="" away=0 unknown=0 ticks=0 since_term=0
while kill -0 $slurmd 2>/dev/null; do
    sleep 0.5 & wait $!
    if [[ -n $ending ]]; then
        since_term=$(( since_term + 1 ))
        (( since_term % 4 == 1 )) && { tell_use; tell_steps; }      # every two seconds: nobody knows how many are left
        steps || { tell_use; tell_steps; log "no step left, leaving"; trap '' TERM; kill -TERM $slurmd; wait $slurmd; exit 143; }
        # Without a head nobody else can warn the tasks: TERM now, KILL after ten seconds
        (( since_term == 4 )) && ! head_answers && { alone=1; log "no head: TERM to the tasks here"; signal_tasks TERM; }
        [[ -n $alone ]] && (( since_term == 24 )) && signal_tasks KILL
        [[ -n $alone ]] && (( since_term == 30 )) && { tell_steps; log "leaving without a word to Slurm"; trap '' TERM; steps && kill -KILL "${stepds[@]}"; kill -TERM $slurmd; exit 143; }
        continue
    fi
    ticks=$(( ticks + 1 ))
    (( ticks % 10 == 0 )) || continue       # the rest every 5 seconds
    if (( ticks % 60 == 0 )); then tell_use; else look_at_use; fi
    tell_steps
    if ! head_answers; then
        away=$(( away + 1 ))                # the next slurm-mio of the user starts a new one
        if (( away * 5 >= 600 )) && ! job_steps; then
            log "no head for $(( away * 5 )) s, and nothing runs here: leaving"
            kill -TERM $slurmd; wait $slurmd; exit 1
        fi
        continue
    fi
    away=0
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
