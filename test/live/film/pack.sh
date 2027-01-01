#!/bin/bash
#SBATCH -J film-pack -t 20 -c 2 --mem=16G
source "$1/bin/env.sh" "$1"
ls "$dir/rocks" > /dev/null                                     # NFS
exec "$dir/bin/python" "$dir/bin/pack.py" "$dir" "$ROCKS"
