#!/bin/bash
#SBATCH -J film-poster -t 45 --requeue --open-mode=append
# One picture by all GPUs at once: each makes it with noise of its own, and the sum has hardly any
source "$1/bin/env.sh" "$1"
export SAMPLES=$POSTER_SAMPLES dir
export -f blender
rm -f "$dir"/poster/*.exr "$dir/log/poster.gpus"
# Each task sees all GPUs of its pod, and takes the one with its own number
srun bash -c '
    IFS=, read -ra g <<< "${CUDA_VISIBLE_DEVICES:-}"; export CUDA_VISIBLE_DEVICES=${g[SLURM_LOCALID]:-$SLURM_LOCALID}
    echo "$SLURM_PROCID $(date +%s) $SLURMD_NODENAME $(nvidia-smi --query-gpu=uuid --format=csv,noheader -i "$CUDA_VISIBLE_DEVICES" 2>&1 | tail -1)" >> "$dir/log/poster.gpus"
    blender poster "$SLURM_PROCID"' || exit 1
ls "$dir/poster" > /dev/null                                    # NFS
blender merge "$SLURM_NTASKS"
