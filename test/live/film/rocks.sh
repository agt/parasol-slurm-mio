#!/bin/bash
#SBATCH -J film-rocks -t 20 --mem=4G --requeue --open-mode=append
# Without GPUs. The work is all in rock.py
source "$1/bin/env.sh" "$1"
[[ -s $dir/rocks/$SLURM_ARRAY_TASK_ID.npz ]] || exec "$dir/bin/python" "$dir/bin/rock.py" "$SLURM_ARRAY_TASK_ID" "$dir/rocks/$SLURM_ARRAY_TASK_ID.npz"
