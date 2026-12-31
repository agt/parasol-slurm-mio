#!/bin/bash
# user.sh NUMBER: one user of the night, in the directory of this script. The same NUMBER does the same things.
#   sent         a line for each submission: KEY TASKS KIND yes|doubt JOB (doubt: sbatch failed, but the job may be there)
#   ran/KEY      what the jobs themselves say (work.sh)
#   waits.csv    how long the user waited for slurm-mio: WHAT SECONDS
#   result       the verdict
set -u
number=$1 dir=$(cd "$(dirname "$0")" && pwd); cd "$dir" || exit 1
source ./night.conf
echo $$ > pid; mkdir -p ran out; rm -rf ran/* out/* sent waits.csv result wrong; touch sent
RANDOM=$number
S() { timeout "${T:-600}" $SLURM_MIO "$@"; }
pick() { local a=($1); echo "${a[RANDOM % ${#a[@]}]}"; }
timed() { local what=$1 a=$EPOCHREALTIME rc; shift; "$@"; rc=$?; echo "$what $(( (${EPOCHREALTIME/./} - ${a/./}) / 1000 ))" >> waits.csv; return $rc; }      # milliseconds
wrong() { echo "$*" >> wrong; }
n=0
send() {    # TASKS KIND OPTIONS... -- SECONDS [gpu]; the number of the job in $id
    local tasks=$1 kind=$2 options=() key; shift 2
    key=k$(( ++n ))
    while [[ $1 != -- ]]; do options+=("$1"); shift; done; shift
    id=$(timed sbatch S sbatch --parsable --requeue -J "$key" -o "$dir/out/%x-%j" "${options[@]}" work.sh "$dir" "$key" "$@" 2>> out/sbatch.err)
    if [[ $id =~ ^[0-9]+ ]]; then id=${BASH_REMATCH[0]}; echo "$key $tasks $kind yes $id" >> sent; else id=""; echo "$key $tasks $kind doubt -" >> sent; fi
}
head_pod() { kubectl get pods -l slurm-mio/role=head --field-selector=status.phase=Running -o name | sed 1q; }

do_array() { local k=$(( 5 + RANDOM % 16 )); send $k array -a "1-$k" -c "$(pick '2 4 8')" --mem=4G -t 10 -- $(( 30 + RANDOM % 90 )); }
do_chain() { send 1 chain -c 2 --mem=2G -t 10 -- 20; for _ in 1 2; do [[ -n $id ]] || return; send 1 chain -d "afterok:$id" -c 2 --mem=2G -t 10 -- 20; done; }
do_gpu()   { send 1 gpu -p "$(pick "$CLASSES")" --gpus=1 -c 4 --mem=16G -t 15 --container="$GPU_IMAGE" -- $(( 120 + RANDOM % 180 )) gpu; }
do_gang()  { local k=$(( 1 + RANDOM % GANG_PODS )); send 1 "gang$k" -p "$GANG_CLASS" --reservation=on-demand -N "$k" --ntasks-per-node=1 --gpus-per-node=1 -c 8 --mem=32G -t 15 --container="$GPU_IMAGE" -- $(( 120 + RANDOM % 180 )) gpu; }
typed() { local out; out=$(timed "$1" S "$1" -c 1 --mem=1G -t 5 "${@:2}" 2>> "out/$1.err"); [[ $out == "hello 42" ]] || wrong "a typed $1 said: ${out:-nothing}"; }
do_srun()   { typed srun bash -c 'echo hello $(( 6 * 7 ))'; }
do_salloc() { typed salloc srun bash -c 'echo hello $(( 6 * 7 ))'; }

lose() {    # never while a command is typed: a head that is lost ends that one, and rightly. It fails if there is nothing to lose yet
    local p
    case $(( number % 5 )) in
        0) p=$(head_pod); [[ -n $p ]] && kubectl delete "$p" --grace-period=0 --force > /dev/null 2>&1 && echo "lost the head" >> faults ;;
        1) p=$(kubectl get pods -l slurm-mio/role=job --field-selector=status.phase=Running -o name | sed 1q); [[ -n $p ]] && kubectl delete "$p" --wait=false > /dev/null 2>&1 && echo "lost $p" >> faults ;;
    esac
}

rm -f faults
timed first S true || wrong "slurm-mio did not open"
begin=$SECONDS lost=0
while (( SECONDS - begin < MINUTES * 60 )); do
    "do_$(pick "$MIX")"
    timed squeue S squeue > /dev/null || wrong "squeue failed"
    if [[ $FAULTS == yes ]] && (( ! lost && SECONDS - begin > MINUTES * 20 )); then lose && lost=1; fi
    sleep $(( 1 + RANDOM % PAUSE ))
done
echo submitted > state
end=$(( SECONDS + DRAIN * 60 ))
while left=$(S squeue -h -r -o '%i %j %T %r') || left="no answer"; [[ -n $left ]] && (( SECONDS < end )); do sleep 20; done
if [[ -n $left ]]; then echo "$left" > left; wrong "$(wc -l < left) jobs were not done in time"; S scancel -u "$(id -un)"; else rm -f left; fi
sleep 5; ls ran > /dev/null                                     # NFS
S sacct -X -P -n -S now-1day -o JobID,JobName,State,AllocTRES,Submit,Start,End > sacct.txt || wrong "sacct failed"

# Every task has to have ended once. It may have begun again, but only with a new number of restarts
tasks=0
while read -r key count kind sure id; do
    for (( i = 1; i <= count; i++ )); do
        f=ran/$key; [[ $kind != array ]] || f+=.$i
        ends=$(grep -c '^end' "$f" 2> /dev/null) twice=$(awk '/^start/ { print $2 }' "$f" 2> /dev/null | sort | uniq -d)
        tasks=$(( tasks + 1 ))
        [[ ${ends:-0} != 0 || $sure == yes ]] || { tasks=$(( tasks - 1 )); continue; }
        [[ $ends == 1 ]] || wrong "$f ($kind) ended ${ends:-0} times"
        [[ -z $twice ]] || wrong "$f ($kind) ran twice"
        [[ $kind != gang* && $kind != gpu || $(awk '{ print $2 }' "$f.gpus" 2> /dev/null | sort -u | wc -l) == "$(k=${kind#gang}; [[ $k == gpu ]] && echo 1 || echo "$k")" ]] || wrong "$f ($kind) did not have a GPU in each pod"
    done
    done_=$(awk -F'|' -v j="$id" '{ split($1, n, "_") } n[1] == j && $3 == "COMPLETED"' sacct.txt | wc -l)
    [[ $sure != yes || $done_ == "$count" ]] || wrong "sacct has $done_ of $count tasks of $key as COMPLETED"
done < sent
{
    [[ -s wrong ]] && echo "NOT OK  $(id -un) ($number): $(wc -l < wrong) faults in $tasks tasks" || echo "ok      $(id -un) ($number): $tasks tasks$(sed 's/^/, /' faults 2> /dev/null)"
    sed 's/^/        /' wrong 2> /dev/null | sed 10q
} > result.new && mv result.new result
echo done > state
