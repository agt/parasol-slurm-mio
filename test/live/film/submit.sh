#!/bin/bash
# submit.sh DIR: all jobs of the film, to be called in the shell of the head. Called again it makes only what is not there yet
set -euo pipefail
dir=$(cd "$1" && pwd); source "$dir/bin/env.sh" "$dir"; cd "$dir/log"
send() {
    local id out=%x-%j.out; [[ " $* " != *" -a "* ]] || out=%x-%A_%a.out
    id=$(sbatch --parsable --container="$IMAGE" -o "$out" "$@") || { echo "sbatch failed: $*" >&2; exit 1; }
    echo "${id%%;*}"
}
missing() { local i; for (( i = 1; i <= $1; i++ )); do [[ -s $(printf "$2" $i) ]] || printf '%s,' $i; done | sed 's/,$//'; }
after="" all=""

todo=$(missing "$ROCKS" "$dir/rocks/%d.npz")
if [[ -n $todo ]]; then
    [[ $todo != "$(seq -s, "$ROCKS")" ]] || todo=1-$ROCKS
    rocks=$(send -a "$todo" -c "$ROCK_CPUS" "$dir/bin/rocks.sh" "$dir"); echo "rocks   $rocks"
    after="-d afterany:$rocks"                                  # pack.py says how many are missing, and all others are cancelled then
fi
pack=$(send $after "$dir/bin/pack.sh" "$dir"); echo "pack    $pack"

if (( FRAMES )); then
    a=$(send -d "afterok:$pack" -a "1-$(( (FRAMES + CHUNK - 1) / CHUNK ))%$XLARGE" -p xlarge --reservation="$RESERVATION" "$dir/bin/frames.sh" "$dir" a); echo "film a  $a"
    all+=":$a"
fi
if (( FRAMES_B )); then
    # Each class gets chunks as it has GPUs
    chunks=$(( (FRAMES_B + CHUNK - 1) / CHUNK )) total=0 i=0
    for o in $OTHERS; do total=$(( total + ${o#*:} )); done
    for o in $OTHERS; do
        list=$(for (( c = 0; c < chunks; c++ )); do (( c % total < i || c % total >= i + ${o#*:} )) || printf '%s,' $(( c + 1 )); done)
        i=$(( i + ${o#*:} ))
        [[ -n $list ]] || continue
        b=$(send -d "afterok:$pack" -a "${list%,}%${o#*:}" -p "${o%:*}" "$dir/bin/frames.sh" "$dir" b); echo "film b  $b on ${o%:*}"
        all+=":$b"
    done
fi
if (( POSTER_PODS )); then
    p=$(send -d "${all:+afterany$all,}afterok:$pack" -N "$POSTER_PODS" --ntasks-per-node="$POSTER_GPUS" --gpus-per-node="$POSTER_GPUS" -c 8 --mem=$(( 48 * POSTER_GPUS ))G -p xlarge --reservation="$RESERVATION" "$dir/bin/poster.sh" "$dir")
    echo "poster  $p"; all+=":$p"
fi
echo "cut     $(send -d "afterany$all" "$dir/bin/cut.sh" "$dir")"
