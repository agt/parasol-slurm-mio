#!/bin/bash
# work.sh DIR KEY SECONDS [gpu]: what every job of the night runs. It writes down that it has begun and ended, so that nobody has to believe Slurm
dir=$1 key=$2${SLURM_ARRAY_TASK_ID:+.$SLURM_ARRAY_TASK_ID}
echo "start ${SLURM_RESTART_COUNT:-0} $SLURM_JOB_ID $(date +%s)" >> "$dir/ran/$key"
if [[ ${4:-} == gpu ]]; then
    srun bash -c 'timeout 60 nvidia-smi -L | sed "s/^/gpu $SLURM_PROCID /"' >> "$dir/ran/$key.gpus"
    srun python3 "$dir/burn.py" "$3" || exit 1
else
    end=$(( SECONDS + $3 )); while (( SECONDS < end )); do for (( i = 0; i < 100000; i++ )); do :; done; done
fi
echo "end ${SLURM_RESTART_COUNT:-0} $SLURM_JOB_ID $(date +%s)" >> "$dir/ran/$key"
