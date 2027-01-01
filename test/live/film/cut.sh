#!/bin/bash
#SBATCH -J film-cut -t 60 -c 16 --mem=16G
# The last job: is every frame there, and is it whole? Then it makes the films
source "$1/bin/env.sh" "$1"
bad=0
films() {   # CAMERA FRAMES
    local i out missing=()
    ls "$dir/$1" > /dev/null
    for (( i = 1; i <= $2; i++ )); do
        # A picture that is whole ends with the word IEND and a checksum
        [[ $(tail -c 8 "$dir/$1/$(printf %04d $i).png" 2> /dev/null | head -c 4) == IEND ]] || missing+=("$i")
    done
    if (( ${#missing[@]} )); then echo "NOT OK  film $1: ${#missing[@]} of $2 frames are missing: ${missing[*]:0:20}"; bad=1; return; fi
    out=$("$dir"/ffmpeg/imageio_ffmpeg/binaries/ffmpeg* -v error -y -framerate 24 -i "$dir/$1/%04d.png" -c:v libx264 -crf 17 -pix_fmt yuv420p "$dir/film-$1.mp4" 2>&1) \
        && echo "ok      film $1: all $2 frames, in $dir/film-$1.mp4" || { echo "NOT OK  film $1: $out"; bad=1; }
}
(( ! FRAMES )) || films a "$FRAMES"
(( ! FRAMES_B )) || films b "$FRAMES_B"
if (( POSTER_PODS )); then
    want=$(( POSTER_PODS * POSTER_GPUS )) got=$(awk '{ print $4 }' "$dir/log/poster.gpus" 2> /dev/null | sort -u | wc -l)
    [[ -s $dir/poster.png && $got == "$want" ]] && echo "ok      poster: $want GPUs, all different" || { echo "NOT OK  poster: $got different GPUs of $want"; bad=1; }
fi
cat "$dir"/log/*.csv 2> /dev/null | awk -F, '{ n[$1 "," $2]++; s[$1] += $3; c[$1]++ } END { for (f in n) if (n[f] > 1) twice++; for (k in c) printf "        film %s: %d frames, %.1f s each\n", k, c[k], s[k] / c[k]; print "        rendered twice: " twice + 0 }'
exit $bad
