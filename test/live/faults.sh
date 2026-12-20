#!/bin/bash
# test/live/faults.sh DIR TRACK [FAULT ...]: the four faults of the prototype
# that could lose a user's work, provoked COUNT times each on the real cluster.
# DIR and TRACK as for cluster.sh. FAULT: restart export send srun headloss
set -u
dir=$(readlink -f "$1") track=$2; shift 2
login=$dir/login user=$(basename "$HOME") data=$HOME/private/slurm-probes/$track/data COUNT=${COUNT:-100}
work=$HOME/slurm-probes/faults-$$; mkdir -p "$work"; cd "$work" || exit 1
export AT=slurm-probes/faults-$$
L() { timeout "${T:-200}" "$login" "$@"; }
small="--mem=256M -t 30"
bad=0
no() { echo "NOT OK  $*"; bad=$(( bad + 1 )); }
job() { grep -o '[0-9]*$'; }
state() { L scontrol show job "$1" | grep -o 'JobState=[A-Z_]*' | cut -d= -f2; }
head_pod() { kubectl get pods -n "$user" -l "slurm-probe=$track,dsmlp-slurm/role=head" --field-selector=status.phase=Running -o name | head -1; }

# A kubectl that breaks: the first line of DIR/break says after how many
# milliseconds its connection is cut, and is used up. Without one it is the real one.
real=$(command -v kubectl)
cat > "$dir/bin/kubectl" <<W
#!/bin/bash -p
exec 9> "$dir/break.lock"; flock 9
[[ " \$* " == *" exec "* ]] && read -r ms rest 2>/dev/null < "$dir/break" && sed -i 1d "$dir/break"
flock -u 9; exec 9>&-
[[ -n \${ms:-} ]] || exec $real "\$@"
$real "\$@" <&0 & p=\$!
( sleep "\$(( ms / 1000 )).\$(printf %03d \$(( ms % 1000 )))"; kill -KILL \$p 2>/dev/null && echo cut >> "$dir/cuts" ) > /dev/null 2>&1 &
wait \$p
W
chmod 755 "$dir/bin/kubectl"; : > "$dir/break"; : > "$dir/cuts"
trap 'rm -f "$dir/bin/kubectl" "$dir/break"' EXIT

# 1. slurmctld is killed, again and again, while a job of two pods runs
f_restart() {
    local j lost=0 i before deleted p
    j=$(L sbatch $small -N "${NODES:-2}" --requeue --open-mode=append -o restart.out --wrap 'echo start $SLURM_RESTART_COUNT; srun sh -c "while ls > /dev/null; [ ! -e stop ]; do date +%s >> beat.\$SLURM_PROCID; sleep 1; done"; echo end' | job)
    for i in {1..90}; do [[ -s beat.0 ]] && break; sleep 1; ls > /dev/null; done
    before=$(grep -c ' delete ' "$data/log/broker.log")
    for (( i = 0; i < COUNT; i++ )); do
        until kubectl exec -n "$user" "$(head_pod)" -c head -- pkill -KILL -x slurmctld 2> /dev/null; do lost=$(( lost + 1 )); sleep 0.5; done
        sleep "$(( RANDOM % 3 )).$(( RANDOM % 10 ))"
    done
    sleep 15; squeue_says=$(L squeue -h -j "$j" -o '%i %t'); touch stop; sleep 15
    deleted=$(( $(grep -c ' delete ' "$data/log/broker.log") - before ))
    ls > /dev/null
    p=$(awk 'NR > 1 && $1 - last > 10 { gap++ } { last = $1 } END { print gap + 0 }' beat.0)
    echo "        job $j: $(tr '\n' ' ' < restart.out)| state $(state "$j"), deletions $deleted (1 is its own end), gaps over 10 s $p, tries while the head itself was being replaced $lost"
    [[ $squeue_says == "$j R" ]] || no "restart: squeue says $squeue_says"
    [[ $(cat restart.out) == $'start 0\nend' && $(state "$j") == COMPLETED && $deleted == 1 ]] && echo "ok      restart: $COUNT kills of slurmctld" || no restart
}

# 1b. the same with the whole head pod
f_headloss() {
    local j i n=$(( (COUNT + 9) / 10 )) p
    j=$(L sbatch $small --requeue --open-mode=append -o headloss.out --wrap 'echo start $SLURM_RESTART_COUNT; while ls > /dev/null; [ ! -e stop2 ]; do sleep 1; done; echo end' | job)
    for i in {1..90}; do [[ -s headloss.out ]] && break; sleep 1; ls > /dev/null; done
    for (( i = 0; i < n; i++ )); do
        p=$(head_pod)
        if (( i % 2 )); then kubectl delete -n "$user" "$p" --grace-period=0 --force > /dev/null 2>&1; else kubectl delete -n "$user" "$p" --wait=false > /dev/null; fi
        sleep $(( RANDOM % 5 )); L squeue -h -j "$j" -o '%i %T' > q; [[ $(cat q) == "$j RUNNING" ]] || no "headloss: after loss $i squeue says $(cat q)"
    done
    touch stop2; sleep 10; ls > /dev/null
    [[ $(cat headloss.out) == $'start 0\nend' && $(state "$j") == COMPLETED ]] && echo "ok      headloss: $n heads lost" || no "headloss: $(cat headloss.out) $(state "$j")"
}

# 2. variables that a script in the head could use itself
f_export() {
    local v w out fail=0
    printf '#!/bin/bash\nprintf "%%s|" "$v" "$i" "$HOME" "$PATH" "$tool" "$token" "$PYTHONPATH" "$LD_LIBRARY_PATH" "$SLURM_CONF_X" "$BASH_ENV" "$SBATCH_PARTITION" "$data"\n' > e.sh
    w="v=1,i=two words,HOME=/h,PATH=/p:/usr/bin:/bin,tool=srun,token=0,PYTHONPATH=/nowhere,LD_LIBRARY_PATH=/l,SLURM_CONF_X=c,BASH_ENV=/none,SBATCH_PARTITION=q,data=/d"
    L sbatch $small --wait -o e1 "--export=$w" e.sh > /dev/null || fail=1
    L env v=1 i='two words' HOME_X=1 tool=srun token=0 PYTHONPATH=/nowhere SLURM_CONF_X=c data=/d sbatch $small --wait -o e2 --export=v,i,HOME=/h,PATH=/p:/usr/bin:/bin,tool,token,PYTHONPATH,LD_LIBRARY_PATH=/l,SLURM_CONF_X,BASH_ENV=/none,SBATCH_PARTITION=q,data e.sh > /dev/null || fail=1
    ls > /dev/null
    v='1|two words|/h|/p:/usr/bin:/bin|srun|0|/nowhere|/l|c|/none|q|/d|'
    for out in e1 e2; do [[ $(cat $out) == "$v" ]] || no "export $out: $(cat $out)"; done
    (( fail )) && no "export: sbatch failed" || echo "ok      export"
}

# 3. the connection is cut while a large script is sent: one job, with all of it, or a clear error
f_send() {
    local i j n rc cuts errors=0 wrong=0 twice=0 t
    { echo '#!/bin/bash'; echo 'exit 0'; head -c 2200000 /dev/urandom | base64 | sed 's/^/# /'; echo '# the end'; } > big.sh
    t=$(date +%s%N); L sbatch -H -J warm $small big.sh > /dev/null; t=$(( ($(date +%s%N) - t) / 1000000 ))
    : > "$dir/cuts"
    for (( i = 0; i < COUNT; i++ )); do
        for (( n = RANDOM % 3; n >= 0; n-- )); do echo $(( RANDOM * (t + 200) / 32768 )); done > "$dir/break"
        j=$(L sbatch -H -J "send$i" $small big.sh 2> "send$i.err" | job); rc=$?
        : > "$dir/break"
        n=$(L squeue -h -n "send$i" | wc -l)
        (( n > 1 )) && twice=$(( twice + 1 ))
        if [[ -z $j ]]; then errors=$(( errors + 1 )); echo "        $i: $(tail -1 "send$i.err"), and $n jobs"; continue; fi
        cmp -s big.sh "$data/state/hash.$(( j % 10 ))/job.$j/script" <(:) 2> /dev/null
        diff -q <(tr -d '\0' < "$data/state/hash.$(( j % 10 ))/job.$j/script") big.sh > /dev/null || { wrong=$(( wrong + 1 )); echo "        $i: job $j has another script"; }
        (( n == 1 )) || { wrong=$(( wrong + 1 )); echo "        $i: $n jobs"; }
        L scancel "$j"
    done
    L scancel -n warm
    cuts=$(wc -l < "$dir/cuts")
    echo "        one submission takes $t ms; $cuts cuts in $COUNT submissions; $errors ended with an error, $wrong wrong, $twice twice"
    (( wrong + twice + errors == 0 )) && echo "ok      send: $COUNT" || no send
}

# 4. the connection of srun is cut: the program must run once, whatever it prints
f_srun() {
    local i n rc cuts again=0 silent=0 done_=0 told=0
    cat > once.sh <<'P'
#!/bin/bash
echo "$1 $(date +%s.%N)" >> "ran.$1"
echo "Unable to connect to the server: error dialing backend: connection refused"
echo "srun: error: command terminated with exit code 137" >&2
for i in 1 2 3 4 5 6 7 8; do echo "line $i"; sleep .5; done
exit 3
P
    chmod 755 once.sh; : > "$dir/cuts"
    srun_one() {
        local i=$1 rc n
        T=120 L srun $small -J "srun$i" ./once.sh "$i" > "srun$i.out" 2> "srun$i.err"; rc=$?
        sleep 2; ls > /dev/null; n=$(cat "ran.$i" 2>/dev/null | wc -l)
        echo "$rc $n $(grep -c '^line' "srun$i.out")" > "srun$i.res"
    }
    for (( i = 0; i < COUNT; i++ )); do
        while (( $(jobs -rp | wc -l) >= 5 )); do wait -n; done
        for (( n = RANDOM % 3; n > 0; n-- )); do echo $(( RANDOM * 10000 / 32768 )); done >> "$dir/break"
        srun_one $i &
        sleep 0.3
    done
    wait; : > "$dir/break"
    cuts=$(wc -l < "$dir/cuts")
    for (( i = 0; i < COUNT; i++ )); do
        read -r rc n lines < "srun$i.res"
        (( n > 1 )) && { again=$(( again + 1 )); echo "        $i ran $n times"; }
        if (( rc == 3 && n == 1 && lines == 8 )); then done_=$(( done_ + 1 ))
        elif (( rc != 0 && rc != 3 )) && [[ -s srun$i.err ]]; then told=$(( told + 1 ))
        else silent=$(( silent + 1 )); echo "        $i: rc=$rc ran=$n lines=$lines: $(tail -1 "srun$i.err")"; fi
    done
    echo "        $cuts cuts in $COUNT runs: $done_ undisturbed, $told ended with an error, $silent wrong, $again ran twice"
    grep -h 'error' srun*.err | grep -v 137 | sort | uniq -c | sort -rn | head -5
    (( silent + again == 0 )) && echo "ok      srun: $COUNT" || no srun
}

# The first command of the day, ten times at once; and idle closing. Needs IDLE=20 for cluster.sh, so it runs only when named
f_open() {
    local i n rc=0 j k
    kubectl delete job -n "$user" -l "slurm-probe=$track,dsmlp-slurm/role=head" --ignore-not-found > /dev/null
    for i in {1..10}; do { L squeue > "open$i.out" 2> "open$i.err"; echo $? > "open$i.rc"; } & done; wait
    n=$(kubectl get pods -n "$user" -l "slurm-probe=$track,dsmlp-slurm/role=head" --field-selector=status.phase=Running -o name | wc -l)
    [[ $(cat open*.rc | sort -u) == 0 && $n == 1 ]] && echo "ok      open: ten at once, one head" || no "open: $n heads; $(cat open*.err | sort | uniq -c)"
    j=$(L sbatch $small -t 1 -o o.out --wrap 'echo first' | job)
    for i in {1..90}; do [[ -e $data/closed ]] && break; sleep 2; ls "$data" > /dev/null; done
    [[ -e $data/closed ]] || no "open: the head did not close when idle"
    sleep 3; n=$(kubectl get pods -n "$user" -l "slurm-probe=$track" --field-selector=status.phase=Running -o name | wc -l)
    (( n == 0 )) || no "open: $n pods run after closing"
    [[ $(state "$j") == COMPLETED ]] || no "open: the job before is $(state "$j")"
    k=$(L sbatch $small --wait -o o2.out --wrap 'echo second' | job)
    [[ $k == $(( j + 1 )) && $(cat o2.out) == second ]] && echo "ok      open: closed when idle, opened again, job $j is remembered, the next is $k" || no "open: $j then $k"
}

for f in ${*:-export send srun restart headloss}; do "f_$f"; done
echo "files in $work"
(( bad == 0 ))
