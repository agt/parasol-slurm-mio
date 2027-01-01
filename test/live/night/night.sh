#!/bin/bash
# The night before the deadline: many users at once, each with a Slurm of their own. See ../night.md
#   night.sh CONF USERS check             can each account open its Slurm and run one job? One after another
#   night.sh CONF USERS start             the night begins. It goes on without this terminal
#   night.sh CONF USERS status            how far each of them is
#   night.sh CONF USERS collect DIR       fetch the results and say what they come to
#   night.sh CONF USERS stop              no more submissions, and cancel all jobs of the night's users
# USERS is a file with a name of a test account in each line. "stop" cancels all that these accounts have, so they must be used for nothing else
set -uo pipefail
conf=$(readlink -f "$1") here=$(cd "$(dirname "$0")" && pwd)
mapfile -t users < <(grep -oE '^[A-Za-z0-9_-]+' "$2")
(( ${#users[@]} )) || { echo "no users in $2"; exit 1; }
source "$conf"
[[ $PLACE != *COURSE* && $PLACE != *NN* ]] || { echo "set PLACE in $conf"; exit 1; }
as() { ${AS//'{}'/$1} "${@:2}"; }                               # USER COMMAND, which a shell of the user reads
place() { echo "${PLACE//'{}'/$1}/slurm-night"; }
failed=0
case $3 in
    check)
        for u in "${users[@]}"; do
            tar -C "$here" -cf - user.sh work.sh burn.py | as "$u" "mkdir -p '$(place "$u")' && tar -C '$(place "$u")' -xf -" && as "$u" "cat > '$(place "$u")/night.conf'" < "$conf" \
                && out=$(as "$u" "cd '$(place "$u")' && timeout 900 $SLURM_MIO sbatch --wait -c 1 --mem=1G -t 5 -o hello --wrap 'echo hello' > /dev/null && ls > /dev/null && cat hello" < /dev/null 2>&1) \
                && [[ $out == *hello ]] && echo "ok      $u" || { echo "NOT OK  $u: ${out:-no access}"; failed=1; }
        done ;;
    start)
        i=0
        for u in "${users[@]}"; do
            i=$(( i + 1 ))
            as "$u" "cat > '$(place "$u")/night.conf'" < "$conf" \
                && as "$u" "cd '$(place "$u")' && rm -f state result && { nohup setsid bash user.sh $i > log 2>&1 < /dev/null & }" < /dev/null && echo "$(date +%T) $u" || { echo "NOT OK  $u did not start"; failed=1; }
            sleep "$STAGGER"
        done ;;
    status)
        for u in "${users[@]}"; do echo "$u: $(as "$u" "cd '$(place "$u")' && { cat state 2> /dev/null || echo submitting; } && wc -l < sent" < /dev/null 2>&1 | paste -sd' ') submissions"; done ;;
    stop)
        for u in "${users[@]}"; do as "$u" "cd '$(place "$u")' && kill -- -\$(cat pid) 2> /dev/null; $SLURM_MIO scancel -u $u" < /dev/null && echo "$u stopped" || { echo "NOT OK  $u"; failed=1; }; done ;;
    collect)
        to=$(mkdir -p "$4" && cd "$4" && pwd)
        for u in "${users[@]}"; do
            mkdir -p "$to/$u" && as "$u" "cd '$(place "$u")' && tar -cf - --exclude=out --exclude='*.py' ." < /dev/null | tar -C "$to/$u" -xf - || echo "NOT OK  $u: nothing fetched"
            [[ -s $to/$u/result ]] && cat "$to/$u/result" || echo "NOT OK  $u: not done"
        done | tee "$to/results"
        grep -q '^NOT OK' "$to/results" && failed=1
        echo "        $(grep -c '^ok' "$to/results") of ${#users[@]} users without a fault"
        for what in first squeue sbatch srun salloc; do
            cat "$to"/*/waits.csv | awk -v w=$what '$1 == w { print $2 }' | sort -n | awk -v w=$what '{ a[NR] = $1 } END { if (NR) printf "        %s: %d times, half within %.1f s, 95%% within %.1f s, longest %.1f s\n", w, NR, a[int((NR + 1) / 2)] / 1000, a[int(NR * .95 + .999)] / 1000, a[NR] / 1000 }'
        done ;;
    *) sed -n '2,9s/^# //p' "$0"; exit 1 ;;
esac
exit $failed
