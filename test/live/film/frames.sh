#!/bin/bash
#SBATCH -J film-frames -t 45 -c 8 --mem=48G --gpus=1 --requeue --open-mode=append
# frames.sh DIR CAMERA: element N of the array renders the Nth CHUNK of frames
source "$1/bin/env.sh" "$1"
[[ $2 == a ]] || export FRAMES=$FRAMES_B WIDTH=$WIDTH_B
first=$(( (SLURM_ARRAY_TASK_ID - 1) * CHUNK + 1 )) last=$(( SLURM_ARRAY_TASK_ID * CHUNK ))
blender frames "$2" "$first" $(( last < FRAMES ? last : FRAMES ))
