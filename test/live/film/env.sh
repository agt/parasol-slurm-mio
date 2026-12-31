# Each job of the film reads this first, with DIR in its place: source DIR/bin/env.sh DIR
dir=$1
set -a; source "$dir/film.conf"; set +a
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1
# Libraries of the desktop that Blender wants and an image may lack: libs.sh puts them there
[[ ! -d $dir/lib ]] || export LD_LIBRARY_PATH=$dir/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
blender() { "$dir/blender/blender" -b --factory-startup --python-use-system-env --python-exit-code 1 -P "$dir/bin/scene.py" -- "$dir" "$@"; }
